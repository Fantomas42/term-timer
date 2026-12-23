"""
Demonstration of the door during a session, with made up data.

A solve lives above the keys and the status bar while lines come over it,
then joins the history. Nothing is timed, read nor stored: it is made to
drag the window, to go back in the history, to press Ctrl+Z or Ctrl+C, and
to see what the terminal does of it.
"""
import asyncio
import signal
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Final

from rich.text import Text

from term_timer.client.keyboard import Key as TypedKey
from term_timer.client.keyboard import Keyboard
from term_timer.constants import REFRESH
from term_timer.formatter import format_time
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import living_frame
from term_timer.interface.design.bricks.keys import Key
from term_timer.interface.design.bricks.keys import keys
from term_timer.interface.design.bricks.status import Status
from term_timer.interface.design.bricks.status import status
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import TerminalTheme

BLOCKS: Final = 15

# A frame of twelve lines: it has two rules, its time and its steps
STEPS: Final = (
    'Cross', 'F2L 1', 'F2L 2', 'F2L 3', 'F2L 4', 'EOLL', 'COLL', 'PLL', 'AUF',
)

RESULTS: Final = 50

SOLVING_KEYS: Final = (Key('q', 'Quit'),)

DECISION_KEYS: Final = (
    Key('any key', 'Save & next', "F F'"), Key('d', 'DNF'), Key('2', '+2'),
    Key('r', 'Retry'), Key('z', 'Discard'), Key('k', 'Discard & quit'),
    Key('q', 'Save & quit', "B B'"),
)


class Demonstration:
    """A made up session."""

    def __init__(
            self, lines: int, pause: float, stay: float, *, crash: bool,
    ) -> None:
        """
        Prepare the session.

        Args:
            lines: Lines written above what lives.
            pause: Seconds of each solve.
            stay: Seconds left at the end.
            crash: Whether to fail half way.

        """
        self.lines = lines
        self.pause = pause
        self.stay = stay
        self.crash = crash
        self.offered: tuple[Key, ...] = SOLVING_KEYS
        self.state = Status(
            kind='solve', name='reprise-lent', cube='GANi4_FB22', battery=87,
            gyroscope=True,
        )
        self.number = 0

    def draw_footer(self, theme: TerminalTheme, width: int) -> list[Text]:
        """
        Draw the keys and the status bar.

        Returns:
            The lines.

        """
        return [
            *keys(theme, self.offered, width),
            *status(theme, self.state, width),
        ]

    @staticmethod
    def solve_at(
            block: int, elapsed: int, done: int,
    ) -> Callable[[TerminalTheme, int], list[Text]]:
        """
        Prepare the drawing of a solve.

        Args:
            block: Its number.
            elapsed: Its time, in nanoseconds.
            done: How many steps are over; all of them for a solve ended.

        Returns:
            What draws it.

        """
        def draw(theme: TerminalTheme, width: int) -> list[Text]:
            title = paint(theme, (f'Attempt { block:02}', 'bold text'))
            body = [
                paint(theme, (format_time(elapsed), 'bold accent')),
                *(
                    paint(theme, (step, 'text' if index < done else 'faint'))
                    for index, step in enumerate(STEPS)
                ),
            ]
            if done < len(STEPS):
                return living_frame(
                    theme, title, body, width,
                    state=paint(theme, ('running', 'accent')),
                )
            return frame(
                theme, title, body, width, colour='good',
                state=paint(theme, ('ended', 'good')),
            )

        return draw

    async def solve(self, block: int) -> None:
        """
        Let the time run, then let lines come above it.

        Args:
            block: Number of the solve.

        """
        start = time.perf_counter_ns()
        length = max(1, int(self.pause * 1e9))
        elapsed = 0
        while elapsed < length:
            elapsed = max(1, time.perf_counter_ns() - start)
            done = min(elapsed * len(STEPS) // length, len(STEPS) - 1)
            SCREEN.live(self.solve_at(block, elapsed, done))
            await asyncio.sleep(REFRESH)

        for _ in range(self.lines // BLOCKS):
            self.number += 1
            line = f'L{ self.number:03} { "·" * (self.number % 60) }|'
            # Through the door or by a stray print, it is the same
            if self.number % 2:
                print(line)  # ruff: ignore[print]
            else:
                SCREEN.show([line])

        SCREEN.live(self.solve_at(block, elapsed, len(STEPS)))
        SCREEN.settle(
            lambda: [
                plain_heading(f'Attempt { block:02}', format_time(elapsed)),
            ],
        )

    async def play(self) -> None:
        """
        Play the session.

        Raises:
            RuntimeError: Half way, when a failure is asked for.

        """
        for block in range(1, BLOCKS + 1):
            self.state = replace(
                self.state,
                count=f'{ block }/{ BLOCKS }',
                battery={5: 24, 6: 24, 7: 12}.get(block, 87),
                free_play=block in {3, 4},
                cube_lost=block in {8, 9},
            )
            SCREEN.refresh()
            if not SCREEN.pinned and block == 8:
                SCREEN.show(['The cube is gone'])
            await self.solve(block)
            if self.crash and block == BLOCKS // 2:
                msg = 'crash asked for'
                raise RuntimeError(msg)

        self.offered = DECISION_KEYS
        SCREEN.refresh()
        SCREEN.show(
            f'R{ row:02} result { "·" * 40 }' for row in range(1, RESULTS + 1)
        )
        await asyncio.sleep(self.stay)

    async def run(self) -> int:
        """
        Play the session until its end, a key or a signal.

        Returns:
            The process exit code.

        """
        loop = asyncio.get_running_loop()
        task = asyncio.ensure_future(self.play())
        for name in ('SIGINT', 'SIGTERM', 'SIGHUP'):
            if number := getattr(signal, name, None):
                loop.add_signal_handler(number, task.cancel)

        def leave(key: TypedKey | None = None) -> None:
            if key is None or key.char == 'q':
                task.cancel()

        try:
            with Keyboard(leave, leave), SCREEN.session(self.draw_footer):
                await task
        except asyncio.CancelledError:
            SCREEN.show(['Stopped.'])

        return 0
