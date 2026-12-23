"""
The client of a drill: one algorithm, rep after rep.

There is no scramble to show nor decision to take. The daemon follows
the moves, and measures the reps; what is added here is what a driller
says of them.
"""
import time
from argparse import Namespace
from typing import Any

from term_timer.client.cube import CubeSource
from term_timer.client.request import complete_options
from term_timer.client.screen import SolveScreen
from term_timer.client.solve import SolveClient
from term_timer.config import CUBE_METHOD
from term_timer.formatter import format_delta
from term_timer.formatter import format_fluency
from term_timer.formatter import format_time
from term_timer.interface.sounds import SOUND_PLAYER
from term_timer.interface.stats import DrillStatisticsReporter
from term_timer.protocol.frames import DRILL_TOPIC
from term_timer.protocol.frames import Kind


class DrillScreen(SolveScreen):
    """What a solver sees of a drill."""

    def header_line(
            self, drill: dict[str, Any], times: int, duration: int,
    ) -> None:
        """
        Show what is drilled.

        Args:
            drill: The algorithm and its length, as told by the daemon.
            times: Reps to do, 0 for no limit.
            duration: Seconds it lasts, 0 for no limit.

        """
        suffix = f' x{ times }' if times else ''
        if duration:
            minutes, seconds = divmod(duration, 60)
            suffix += ' | ' + (
                f'{ minutes }:{ seconds:02d}' if minutes else f'{ seconds }s'
            )

        self.console.print(
            f'Drilling: [moves]{ drill["algorithm"] }[/moves]'
            f' ({ drill["htm"] } HTM){ suffix }',
            style='driller',
        )

    def ready_line(self) -> None:
        """Show how to start a rep."""
        self.console.print(
            'Execute the algorithm on the cube to time the rep,'
            if self.bluetooth_interface
            else 'Press any key to start/stop the timer,',
            '[[key]q[/key]] to quit.',
            end='', style='consign',
        )

    def rep_line(self, rep: dict[str, Any], delta: int | None) -> None:
        """
        Show what a rep is worth.

        Args:
            rep: The rep, as told by the daemon.
            delta: Its difference with the one before, None without one.

        """
        fluency = rep['fluency']

        self.console.print(
            f'[duration]Rep #{ rep["counter"]:03d}:[/duration]',
            f'[time]{ format_time(rep["time"]) }[/time]'
            f' [tps]{ rep["tps"]:05.2f} TPS[/tps]'
            f'{ f" { format_fluency(fluency) }" if fluency else "" }'
            f'{ "" if delta is None else f" { format_delta(delta) }" }',
        )

    def bad_move_line(self, move: str, expected: str) -> None:
        """
        Show the move that ends the drill.

        Args:
            move: The move made.
            expected: The one of the algorithm.

        """
        self.console.print(
            '😵 [warning]Bad move: '
            f'[moves]{ move }[/moves] - expected '
            f'[moves]{ expected }[/moves][/warning]',
        )


class DrillClient(SolveClient):
    """A drill session, seen from a terminal."""

    kind = Kind.DRILL
    screen: DrillScreen

    def __init__(
            self,
            options: Namespace,
            request: dict[str, Any],
            cube: CubeSource | None = None,
    ) -> None:
        """
        Prepare a drill, nothing being started yet.

        Args:
            options: The command line.
            request: Options of the session, as the daemon takes them.
            cube: The cube of the routine this session is a step of.

        """
        super().__init__(
            complete_options(options, CUBE_METHOD), request, cube=cube,
        )

        self.reps: list[dict[str, Any]] = []
        self.opened = time.monotonic()

        self.handlers[DRILL_TOPIC] = self.on_drill

    def build_screen(self) -> DrillScreen:
        """
        Prepare what draws the session.

        Returns:
            The screen.

        """
        return DrillScreen(self.options)

    def announce(self) -> bool:
        """
        Say what is drilled.

        Returns:
            Whether it can go on.

        """
        self.read_info()
        self.opened = time.monotonic()
        self.screen.header_line(
            self.info['drill'], self.options.times, self.options.duration,
        )

        return True

    @property
    def remaining(self) -> dict[str, Any] | None:
        """What is left to ask for, None when all was done."""
        request = super().remaining

        if request is not None and request['duration'] and self.info:
            request['duration'] -= time.monotonic() - self.opened
            if request['duration'] <= 0:
                return None

        return request

    async def show_scramble(self, *, cubed: bool) -> None:
        """
        Show nothing: a rep has no scramble, only a state to start from.

        Args:
            cubed: Whether a cube tells how it goes.

        """

    # The events

    async def on_state(self, data: dict[str, Any]) -> None:
        """
        Show the state the rep enters.

        Args:
            data: The state.

        """
        await super().on_state(data)

        if self.state == 'scrambled':
            await self.screen.wipe()
            self.screen.bluetooth_interface = (
                self.cube.bluetooth_interface if self.info['source']
                else None
            )
            self.screen.ready_line()

    async def on_result(self, data: dict[str, Any]) -> None:
        """
        Wait for what is measured of the rep, told next.

        Args:
            data: The result.

        """

    async def on_drill(self, data: dict[str, Any]) -> None:
        """
        Show a rep, once over.

        Args:
            data: What is measured of it.

        """
        self.attempts += 1
        self.reps.append(data)

        await self.screen.wipe()
        SOUND_PLAYER.solve_step()
        self.screen.rep_line(data, self.stats['delta'])

    async def on_cancel(self, data: dict[str, Any]) -> None:
        """
        Forget a rep, a wrong move being shown.

        Args:
            data: Why it is.

        """
        await super().on_cancel(data)

        if data['reason'] == 'bad_move':
            self.screen.bad_move_line(data['move'], data['expected'])

    def exhausted(self) -> None:
        """Say nothing of a drill whose time is over."""

    # Once it is over

    async def summarize(self) -> None:
        """Say what the reps were worth."""
        await self.screen.wipe()
        if len(self.reps) < 2 or (
                self.chained and not self.options.show_stats
        ):
            return

        DrillStatisticsReporter(
            [rep['time'] for rep in self.reps],
            [rep['tps'] for rep in self.reps],
            [rep['fluency'] for rep in self.reps],
            qtm=self.info['drill']['qtm'],
        ).print_summary()
