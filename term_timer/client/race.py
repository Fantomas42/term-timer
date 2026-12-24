"""
The clients of the sessions made on one scramble: daily and ghost.

A race is a solving session whose attempts share a scramble. The daemon
finds it, elects the ghost to beat and gives its times; what is added
here is the time to beat, and the review of the scramble at the end.
"""
import logging
from argparse import Namespace
from pathlib import Path
from typing import Any

from term_timer.bluetooth.replay import load_scramble_replay
from term_timer.client.cube import CubeSource
from term_timer.client.review import Subject
from term_timer.client.review import daily_subject
from term_timer.client.review import ghost_subject
from term_timer.client.review import print_scramble_review
from term_timer.client.solve import SolveClient
from term_timer.constants import DAILY_DIRECTORY
from term_timer.constants import GHOSTS_DIRECTORY
from term_timer.engine.race import join_reference
from term_timer.exceptions import ReplayError
from term_timer.interface.design.bricks.message import MessageKind
from term_timer.interface.screens.race import outrun
from term_timer.interface.screens.result import gap
from term_timer.protocol.frames import Kind
from term_timer.solve import Solve

logger = logging.getLogger(__name__)


class RaceClient(SolveClient):
    """A session whose attempts are all made on one scramble."""

    directory: Path

    def __init__(
            self,
            options: Namespace,
            request: dict[str, Any],
            cube: CubeSource | None = None,
    ) -> None:
        """
        Prepare a race, nothing being started yet.

        Args:
            options: The command line.
            request: Options of the session, as the daemon takes them.
            cube: The cube of the routine this session is a step of.

        """
        super().__init__(options, request, cube=cube)

        # Read once the scramble is known, the replay having to solve it
        self.replaying = bool(options.replay)

    @property
    def title(self) -> str:
        """What the race is called in the status bar."""
        return str(self.info.get('name', ''))

    @property
    def subject(self) -> Subject:
        """The scramble, for the review of its attempts."""
        raise NotImplementedError

    @property
    def race(self) -> dict[str, Any]:
        """What is raced, as the daemon tells it."""
        race: dict[str, Any] = self.info['race']

        return race

    def announce(self) -> bool:
        """
        Name the attempts after the race, once it is known.

        Returns:
            Whether it can be run: a replay of another scramble cannot.

        """
        self.read_info()

        try:
            self.replay = load_scramble_replay(
                self.options.replay, self.race['scramble'],
            )
        except ReplayError as error:
            self.screen.say(str(error), 'bad')
            self.code = 1
            return False

        self.screen.noun = f'{ self.subject.title } attempt'

        return super().announce()

    async def on_scramble(self, data: dict[str, Any]) -> None:
        """
        Note the scramble, and the time to beat on it.

        It is told before the scramble, and holds until the next one: an
        attempt that wins is only raced by those after it.

        Args:
            data: The scramble.

        """
        await super().on_scramble(data)
        self.screen.target = self.race['time']

    def verdict(
            self, solve: Solve, *, changed: bool,
    ) -> tuple[str, MessageKind]:
        """
        Tell what became of an attempt that is kept.

        Two seconds more can lose a race that was won.

        Args:
            solve: The attempt.
            changed: Whether its penalty is not the one it stopped with.

        Returns:
            The words after its name, and what the light tells.

        """
        message, kind = super().verdict(solve, changed=changed)
        time, target = solve.final_time, self.screen.target
        if changed and time and target is not None:
            word, colour = outrun(time, target)
            message += f' [{ colour }]{ word } { gap(time - target)[0] }'
            message += f'[/{ colour }]'

        return message, kind

    def build_solve(self, data: dict[str, Any], rank: int) -> Solve:
        """
        Make a solve of what is stored.

        Args:
            data: The solve, as it is stored.
            rank: Its rank among the attempts.

        Returns:
            The solve, linked to the page of its race.

        """
        solve = super().build_solve(data, rank)
        solve.directory = self.directory

        return solve

    async def summarize(self) -> None:
        """
        Review the scramble, all its attempts included.

        Leaving a race shows what reading it again later would. There is
        nothing to compare as long as it has one attempt.
        """
        if self.chained:
            await super().summarize()
            return

        await self.screen.wipe()
        if not self.info:
            return

        stack = [*await self.read_history()]
        # Neither a free play nor a solve no disk took is in there
        known = {
            (data['date'], data['time'], data['scramble']) for data in stack
        }
        stack += [
            data for solve in self.solves
            if (
                (data := solve.as_save)['date'], data['time'],
                data['scramble'],
            ) not in known
        ]

        if len(stack) > 1:
            subject = self.subject
            if self.options.free_play:
                # What was not written cannot be read again
                subject = subject._replace(command='')
            print_scramble_review(
                self.options,
                [
                    self.build_solve(data, rank)
                    for rank, data in enumerate(stack, 1)
                ],
                subject,
            )


class DailyClient(RaceClient):
    """The scramble of a day."""

    kind = Kind.DAILY
    directory = DAILY_DIRECTORY

    @property
    def subject(self) -> Subject:
        """The scramble, for the review of its attempts."""
        return daily_subject(self.info['name'], self.options.cube)


class GhostClient(RaceClient):
    """The scramble of a former solve."""

    kind = Kind.GHOST
    directory = GHOSTS_DIRECTORY

    @property
    def title(self) -> str:
        """What the race is called in the status bar."""
        return str(self.race['label']) if self.info else ''

    @property
    def subject(self) -> Subject:
        """The scramble, for the review of its attempts."""
        return ghost_subject(
            self.info['name'], self.race['label'], self.options.cube,
        )

    async def ask_history(self, name: str) -> list[Any]:
        """
        Ask the daemon for the attempts on the scramble.

        Args:
            name: Key of the scramble.

        Returns:
            The attempts, oldest first, the reference being one of them
            even when nothing was written yet.

        """
        logger.info('Reading the attempts on %s', name)
        found = await self.daemon.request('ghosts.get', **{
            option: value for option, value in self.request.items()
            if option in {
                'cube_size', 'reference', 'sessions', 'excluded', 'devices',
            }
        })

        return join_reference(found['solves'], found['solve'])
