"""A session of drill: its reps, which nothing keeps."""
import asyncio
from typing import Any

from cubing_algs.algorithm import Algorithm
from cubing_algs.parsing import parse_moves

from term_timer.constants import SECOND
from term_timer.daemon.options import DrillOptions
from term_timer.daemon.options import SessionRequest
from term_timer.daemon.report import statistics_report
from term_timer.engine.drill import DrillEngine
from term_timer.engine.events import END_TOPIC
from term_timer.engine.events import End
from term_timer.engine.events import Event
from term_timer.engine.events import Result
from term_timer.hosting.session import HostedSession
from term_timer.hosting.session import Kept
from term_timer.hosting.session import Party
from term_timer.logger import spawn
from term_timer.protocol.frames import DRILL_TOPIC
from term_timer.protocol.frames import STATS_TOPIC
from term_timer.solve import Solve
from term_timer.stats import Statistics
from term_timer.transform import drop_rotations


class DrillSession(HostedSession):
    """
    A session whose attempts are the reps of an algorithm.

    No file has them: what is told of a rep is the only trace of it.
    """

    engine: DrillEngine

    def __init__(
            self,
            sid: str,
            request: SessionRequest,
            **hosting: Any,  # ruff: ignore[any-type]
    ) -> None:
        """
        Prepare a session, not opened yet.

        Args:
            sid: Identifier of the session.
            request: What the client asked for.
            hosting: What every session is hosted with.

        """
        self.drill = request.drill or DrillOptions('', Algorithm())

        super().__init__(sid, request, **hosting)

        self.times: list[int] = []
        self.timer: asyncio.Task[None] | None = None

    def build_engine(self) -> DrillEngine:
        """
        Build the rules of the session.

        Returns:
            The engine, not opened yet.

        """
        return DrillEngine(self.request.rules, self.drill.algorithm)

    @property
    def details(self) -> dict[str, Any]:
        """What is repeated."""
        algorithm = self.drill.algorithm

        return {'drill': {
            'algorithm': str(algorithm),
            'htm': algorithm.metrics.htm,
            'qtm': algorithm.metrics.qtm,
        }}

    # Its duration

    async def open(self, pilot: Party) -> None:
        """
        Open the session, its time running from here on.

        Args:
            pilot: The client opening it.

        """
        await super().open(pilot)

        if self.drill.duration:
            self.timer = spawn(self.time_out(), f'drill-{ self.sid }')

    async def time_out(self) -> None:
        """End the session when its time is over, a rep running or not."""
        await asyncio.sleep(self.drill.duration)
        self.timer = None
        await self.shut(End.COMPLETED)

    def tell(self, *events: Event, origin: str = '') -> None:
        """
        Tell events to the clients, the last one stopping the time.

        Args:
            events: The events, in order.
            origin: The client they come from, which knows them already.

        """
        super().tell(*events, origin=origin)

        if self.timer is not None and any(
                event.topic == END_TOPIC for event in events
        ):
            self.timer.cancel()
            self.timer = None

    # In the worker thread

    def load(self) -> None:
        """Read nothing: a drill starts from scratch."""

    def keep(self, result: Result) -> Kept:
        """
        Measure a rep.

        Args:
            result: What the rep is worth.

        Returns:
            The averages of the reps, and this one.

        """
        self.times.append(result.time)
        algorithm = self.drill.algorithm

        return Kept([
            Event(STATS_TOPIC, self.stats()),
            Event(DRILL_TOPIC, {
                'algorithm': str(algorithm),
                'htm': algorithm.metrics.htm,
                'time': result.time,
                'tps': (
                    len(drop_rotations(algorithm)) / (result.time / SECOND)
                    if result.time else 0
                ),
                'fluency': (
                    Solve.compute_fluency(parse_moves(result.timed_moves))
                    if result.moves else 0
                ),
                'counter': result.counter,
            }),
        ])

    def spell(self, result: Result) -> None:
        """
        Show no solve in the result of a rep, which has no scramble.

        Args:
            result: What the rep is worth.

        """

    def stats(self) -> dict[str, Any]:
        """
        Compute the averages of the reps.

        Returns:
            The payload of ``session.stats``.

        """
        return statistics_report(Statistics(self.times))

    def log_lost(self) -> None:
        """Write nothing: a rep is not meant to be in a file."""
