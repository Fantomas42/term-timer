"""A session of solves: alone, or racing on one scramble."""
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from term_timer.constants import SOLVES_DIRECTORY
from term_timer.daemon.options import ScrambleDrawer
from term_timer.daemon.options import SessionRequest
from term_timer.daemon.report import broken_records
from term_timer.daemon.report import record_event
from term_timer.daemon.report import solve_report
from term_timer.daemon.report import stats_report
from term_timer.daemon.storage import RaceStore
from term_timer.daemon.storage import SolveStore
from term_timer.daemon.storage import StorageError
from term_timer.daemon.storage import kind_directory
from term_timer.engine.events import CANCEL_TOPIC
from term_timer.engine.events import Cancel
from term_timer.engine.events import Event
from term_timer.engine.events import Result
from term_timer.engine.events import Settle
from term_timer.engine.race import elect_ghost
from term_timer.engine.steps import GhostSplits
from term_timer.engine.steps import tracked_groups
from term_timer.hosting.session import HostedSession
from term_timer.hosting.session import Kept
from term_timer.protocol.frames import SOLVE_TOPIC
from term_timer.protocol.frames import STATS_TOPIC
from term_timer.protocol.frames import Kind

if TYPE_CHECKING:
    from term_timer.solve import Solve
    from term_timer.solve import SolveData

logger = logging.getLogger(__name__)


@dataclass
class WrittenSolve:
    """
    What became of the attempt waiting for a decision.

    Attributes:
        data: The solve, as it is stored.
        saved: Whether the file has it.

    """

    data: 'SolveData'
    saved: bool


class SolvingSession(HostedSession):
    """A session whose attempts are solves, written in a session file."""

    def __init__(
            self,
            sid: str,
            request: SessionRequest,
            *,
            directory: Path = SOLVES_DIRECTORY,
            **hosting: Any,  # ruff: ignore[any-type]
    ) -> None:
        """
        Prepare a session, not opened yet.

        Args:
            sid: Identifier of the session.
            request: What the client asked for, a race being found.
            directory: Where the session files are, the ones of the
                races being in there too.
            hosting: What every session is hosted with.

        """
        super().__init__(sid, request, **hosting)

        rules = request.rules
        self.race = request.race
        self.store = (SolveStore if self.race is None else RaceStore)(
            rules.cube_size, request.name,
            rules.method, rules.orientation,
            free_play=rules.free_play,
            directory=kind_directory(directory, request.kind),
        )
        if isinstance(self.store, RaceStore) and self.race is not None:
            self.store.reference = self.race.reference
        # The attempt to beat, and its times
        self.ghost: Solve | None = None
        self.splits: GhostSplits = ()
        self.drawer = ScrambleDrawer(request)
        self.written: WrittenSolve | None = None
        # Whether a client removed a solve, the counter being too high
        self.shifted = False

    @property
    def details(self) -> dict[str, Any]:
        """What is raced, when something is."""
        if self.race is None:
            return {}

        return {'race': {
            'scramble': self.race.scramble,
            'label': self.race.label,
            'time': self.ghost and self.ghost.final_time,
        }}

    async def draw(self) -> list[Event]:
        """
        Draw a scramble, the attempt to beat being chosen again.

        Returns:
            The events of the next attempt.

        """
        if self.shifted:
            self.engine.counter = await self.work(self.recount)
        scramble = await self.work(self.drawer.draw)
        if self.race is not None and await self.work(self.elect):
            self.tell_info()

        return self.engine.prepare(scramble, self.splits)

    @property
    def ranked(self) -> bool:
        """
        Whether the counter is the rank of the solve in its file.

        A step of a routine counts its own solves.
        """
        return not (
            self.request.routine and self.request.kind is Kind.SOLVE
        )

    def solve_removed(self, path: Path) -> None:
        """
        Have the next attempt numbered again.

        A solve is edited or deleted by its number, the one this session
        shows.

        Args:
            path: The file a solve was removed from.

        """
        self.shifted = self.shifted or (
            self.ranked and not self.store.free_play
            and path == self.store.path
        )

    # In the worker thread

    def load(self) -> None:
        """Read the solves, the next one counting after them."""
        self.store.load()

        if self.race is not None:
            self.elect()
        if self.ranked:
            self.engine.counter = len(self.store.known) + 1

    def recount(self) -> int:
        """
        Read the rank of the next solve.

        Returns:
            Its rank, the one it had when the file cannot be read.

        """
        self.shifted = False
        try:
            self.store.load()
        except StorageError:
            logger.exception('Session %s cannot count', self.sid)
            return self.engine.counter

        return len(self.store.known) + 1

    def elect(self) -> bool:
        """
        Look for the attempt to beat, the last one having changed it.

        Returns:
            Whether it is another one.

        """
        former, ghost = self.ghost, elect_ghost(self.store.solves())
        if ghost is not None and former is not None and (
                ghost.as_save == former.as_save
        ):
            return False

        self.ghost = ghost
        self.splits = ()
        if ghost is not None and self.request.rules.show_steps:
            try:
                self.splits = ghost.ghost_splits(
                    tracked_groups(self.store.method),
                )
            except Exception:
                # A race without its splits is still a race
                logger.exception(
                    'The ghost of %d cannot be analysed', ghost.date,
                )

        return ghost is not former

    def keep(self, result: Result) -> Kept:
        """
        Write an attempt that just stopped.

        A disk refusing it does not stop the session: the result is told
        as not saved, and the decision tries again.

        Args:
            result: What the attempt is worth.

        Returns:
            The records and the averages it makes, and the solve itself
            when there is no decision to wait for.

        """
        data = result.as_save(self.date)
        self.written = WrittenSolve(data, saved=False)
        try:
            self.store.add(data)
            self.written.saved = not self.store.free_play
        except StorageError:
            logger.exception('Session %s cannot write', self.sid)
            self.log_lost()
            self.store.known = [*self.store.known, data]

        solves = self.store.solves()
        size = self.store.cube_size
        events = [
            record_event('session', record, result.counter)
            for record in broken_records(
                size, solves[:-1], solves,
            )
        ]
        events.append(Event(STATS_TOPIC, stats_report(size, solves)))

        if self.store.free_play:
            events.append(self.settled_event(result))
            self.written = None
            return Kept(events)

        return Kept(events, saved=self.written.saved)

    def settle(self, settlement: Settle) -> list[Event]:
        """
        Write a decision.

        Args:
            settlement: The decision, and what it is about.

        Returns:
            The averages when it changes them, and the settled solve.

        Raises:
            RuntimeError: Nothing was kept before.

        """
        written = self.written
        if written is None:
            msg = 'Nothing to decide of'
            raise RuntimeError(msg)

        result = settlement.result
        data = result.as_save(written.data['date'])
        changed = True

        if settlement.withdrawn:
            if written.saved:
                self.store.withdraw(written.data)
            else:
                # A failed decision may have read the file again, that
                # never had it
                self.store.forget(written.data)
        elif not written.saved:
            self.store.add(data)
        elif data != written.data:
            self.store.correct(written.data, result.flag)
        else:
            changed = self.changed_meanwhile()

        self.written = None

        events = []
        if not settlement.withdrawn:
            events.append(self.settled_event(result))
        if changed:
            events.append(Event(STATS_TOPIC, self.stats()))

        return events

    def changed_meanwhile(self) -> bool:
        """
        Read the file again, for a solve it has already.

        Returns:
            Whether someone changed it since the attempt stopped.

        """
        former = self.store.known
        try:
            self.store.load()
        except StorageError:
            # The solve is in there: what was read last is told
            logger.exception('Session %s cannot read', self.sid)

        return self.store.known != former

    def settled_event(self, result: Result) -> Event:
        """
        Spell the solve the way its file has it.

        Another client may have changed it before its decision, or
        deleted it.

        Args:
            result: What the attempt is worth.

        Returns:
            The event, with the analysis of the solve, the end of the
            attempt without one when it was deleted.

        """
        index = self.store.find(result.as_save(self.date))
        if index is None:
            return Event(CANCEL_TOPIC, {
                'counter': result.counter, 'reason': Cancel.DELETED,
            })

        store = SolveStore(
            self.store.cube_size, self.store.session,
            self.store.method, self.store.orientation,
        )
        store.known = [self.store.known[index]]

        return Event(SOLVE_TOPIC, {
            **solve_report(
                store.solves()[0], result.counter,
                free_play=self.store.free_play,
            ),
            **self.routine,
        })

    def stats(self) -> dict[str, Any]:
        """
        Compute the averages of the session.

        Returns:
            The payload of ``session.stats``.

        """
        return stats_report(self.store.cube_size, self.store.solves())

    def log_lost(self) -> None:
        """Write a solve no file has in the log, moves included."""
        if self.written is not None and not self.written.saved:
            logger.error(
                'Not saved in %s: %s',
                self.store.path, json.dumps(self.written.data),
            )
