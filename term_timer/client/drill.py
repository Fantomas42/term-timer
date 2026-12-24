"""
The client of a drill: one algorithm, rep after rep.

There is no scramble to show nor decision to take. The daemon follows
the moves, and measures the reps; what is added here is what a driller
says of them.
"""
import time
from argparse import Namespace
from functools import partial
from typing import Any

from term_timer.client.cube import CubeSource
from term_timer.client.footer import Footer
from term_timer.client.request import complete_options
from term_timer.client.screen import SolveScreen
from term_timer.client.solve import SolveClient
from term_timer.config import CUBE_METHOD
from term_timer.interface.screens.drill import Drill
from term_timer.interface.screens.drill import Rep
from term_timer.interface.screens.drill import draw_drill
from term_timer.interface.screens.drill import draw_drill_summary
from term_timer.interface.screens.drill import draw_rep
from term_timer.interface.screens.drill import draw_rep_titles
from term_timer.interface.screens.drill import plain_drill
from term_timer.interface.screens.drill import plain_drill_summary
from term_timer.interface.screens.drill import plain_rep
from term_timer.interface.screens.drill import plain_rep_titles
from term_timer.interface.screens.notice import parting
from term_timer.interface.screens.notice import remark
from term_timer.interface.sounds import SOUND_PLAYER
from term_timer.protocol.frames import DRILL_TOPIC
from term_timer.protocol.frames import Kind
from term_timer.stats import DrillStatistics


class DrillScreen(SolveScreen):
    """What a solver sees of a drill."""

    noun = 'Rep'

    def __init__(
            self, options: Namespace, footer: Footer | None = None,
    ) -> None:
        """
        Prepare the screen.

        Args:
            options: The command line, for what it shows.
            footer: The keys and the status bar to pin at the bottom.

        """
        super().__init__(options, footer)

        # Time of the first rep shown, 0 before it
        self.first = 0

    def header_line(self, drill: Drill) -> None:
        """
        Show what is drilled.

        Args:
            drill: The algorithm and its limits.

        """
        self.write_lines(
            partial(draw_drill, drill), partial(plain_drill, drill),
        )

    def rep_line(self, rep: dict[str, Any], delta: int | None) -> None:
        """
        Show what a rep is worth, under titles written once.

        Args:
            rep: The rep, as told by the daemon.
            delta: Its difference with the one before, None without one.

        """
        if not self.first:
            self.first = rep['time']
            self.write_lines(*parting())
            self.write_lines(draw_rep_titles, plain_rep_titles)

        view = Rep(
            rep['counter'], rep['time'], rep['tps'], rep['fluency'], delta,
            self.first,
        )
        self.write_lines(partial(draw_rep, view), partial(plain_rep, view))

    def bad_move_line(self, move: str, expected: str) -> None:
        """
        Show the move that ends the drill.

        Args:
            move: The move made.
            expected: The one of the algorithm.

        """
        self.write_lines(*remark(
            'bad',
            f'[bad]Bad move:[/bad] [bold text]{ move }[/bold text]'
            f' [dim]expected[/dim] [bold text]{ expected }[/bold text]',
        ))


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
        return DrillScreen(self.options, self.footer)

    @property
    def title(self) -> str:
        """What the session is called in the status bar."""
        return str(self.options.algorithm)

    @property
    def progress(self) -> str:
        """Where the drill stands: a rep starts by itself, the next is due."""
        asked = self.request['solves']
        if asked and not self.inherited:
            return f'{ self.attempts }/{ asked }'

        return super().progress

    def announce(self) -> bool:
        """
        Learn what is drilled, said once the cube is there.

        Returns:
            Whether it can go on.

        """
        self.read_info()
        self.opened = time.monotonic()

        return True

    async def connect_cube(self) -> None:
        """Look for the cube, then say what is drilled, on it or by hand."""
        await super().connect_cube()

        drill = self.info['drill']
        self.screen.header_line(Drill(
            drill['algorithm'], drill['htm'],
            self.options.times, self.options.duration,
            cubed=self.cube.connected,
        ))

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
        # No scramble tells it
        self.screen.counter = data['counter']
        await super().on_state(data)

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

        drill = self.info['drill']
        stats = DrillStatistics(
            [rep['time'] for rep in self.reps],
            [rep['tps'] for rep in self.reps],
            [rep['fluency'] for rep in self.reps],
            qtm=drill['qtm'],
        )
        self.screen.write_lines(*parting())
        self.screen.write_lines(
            partial(draw_drill_summary, stats, drill['algorithm']),
            partial(plain_drill_summary, stats, drill['algorithm']),
        )
