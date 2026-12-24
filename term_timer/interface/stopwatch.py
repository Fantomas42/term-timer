"""Stopwatch and timer functionality for solve timing."""
import asyncio
import time
from contextlib import suppress
from functools import partial
from typing import TYPE_CHECKING

from rich.text import Text

from term_timer.config import TIMER_MOTTO
from term_timer.constants import REFRESH
from term_timer.constants import SECOND
from term_timer.formatter import format_time
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.running import Running
from term_timer.interface.screens.running import Step
from term_timer.interface.screens.running import draw_running
from term_timer.interface.screens.running import plain_running
from term_timer.interface.sounds import SOUND_PLAYER

if TYPE_CHECKING:
    from collections.abc import Iterator
    from contextlib import contextmanager

STYLE_THRESHOLDS = (
    (50, 'timer_50'),
    (45, 'timer_45'), (40, 'timer_40'),
    (35, 'timer_35'), (30, 'timer_30'),
    (25, 'timer_25'), (20, 'timer_20'),
    (15, 'timer_15'), (10, 'timer_10'),
    (5, 'timer_05'),
)


class StopWatch:
    """
    Mixin providing stopwatch and timer functionality for solve timing.

    This mixin provides timing functionality for speedcubing solves, including
    a visual stopwatch display that updates in real-time with color-coded time
    thresholds and optional metronome functionality.

    Attributes:
        start_time: Nanosecond timestamp when the solve started.
        end_time: Nanosecond timestamp when the solve ended.
        metronome: Interval in seconds for metronome beeps (0.0 disables).
        target: The time to beat, None when nothing is raced.
        solve_completed_event: Asyncio event signaling solve completion.

    """

    if TYPE_CHECKING:
        # Properties from Scrambler mixin
        @property
        def attempt(self) -> str:
            """What the attempt under way is called."""
            ...

        # Methods of the class using the mixin
        def clear_line(self, *, full: bool) -> None:
            """Clear the current terminal line."""
            ...

        @contextmanager
        def hidden_cursor(self) -> Iterator[None]:
            """Hide the terminal cursor for the duration of a redraw."""
            ...

    def __init__(self) -> None:
        """Initialize the stopwatch with default timing values and events."""
        super().__init__()

        self.start_time: int = 0
        self.end_time: int = 0

        self.metronome: float = 0.0
        self.target: int | None = None
        self.step_width: int = 0

        self.motto: str = TIMER_MOTTO

        # The time and the steps as they are drawn, and the style they were
        # drawn with, empty when the frame has to be drawn again
        self.clock = ''
        self.done_steps: list[Step] = []
        self.shown_style = ''

        self.solve_completed_event = asyncio.Event()

    def add_step(self, step: Step, *, last: bool = False) -> None:
        """
        Note a step done, for the next frame to show it, and sound it.

        Args:
            step: The step.
            last: Whether it ends the solve, which has a sound of its own.

        """
        self.done_steps.append(step)
        self.shown_style = ''
        if last:
            return

        if step.ghost is None:
            SOUND_PLAYER.solve_step()
        elif step.time <= step.ghost:
            SOUND_PLAYER.solve_step_ahead()
        else:
            SOUND_PLAYER.solve_step_behind()

    def init_step_tracking(self) -> None:
        """Prepare the steps of a new solve, where they are followed."""

    def check_and_print_steps(
            self,
            elapsed_time: int,
            style: str,
            *,
            final: bool = False,
    ) -> None:
        """
        Note the steps done since the last frame, where they are followed.

        Args:
            elapsed_time: Time of the frame.
            style: Style of that time.
            final: Whether the time is stopped.

        """

    def running(self, total: int | None = None) -> Running:
        """
        Tell where the attempt stands.

        Args:
            total: Time it was stopped at, None while it runs.

        Returns:
            All there is to draw of it.

        """
        return Running(
            self.attempt, self.motto, self.shown_style or 'timer_base',
            self.clock, tuple(self.done_steps), self.step_width,
            self.target, total,
        )

    def draw_attempt(self, theme: TerminalTheme, width: int) -> list[Text]:
        """
        Draw the attempt as it stands.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines.

        """
        return draw_running(self.running(), theme, width)

    def print_timer(self, elapsed_time: int, style: str) -> None:
        """
        Show the running time, in place of the former one.

        The frame is only drawn again when a step is done, or when the
        time changes its colour.

        Args:
            elapsed_time: The time.
            style: Style of the current time threshold.

        """
        self.clock = format_time(elapsed_time, allow_dnf=False)
        if style == self.shown_style:
            SCREEN.tick(self.clock)
        else:
            self.shown_style = style
            SCREEN.live(self.draw_attempt, self.clock)

    def print_stopped(self, total: int) -> None:
        """
        Let the steps join the history, the time being told elsewhere.

        Without steps, the exact time stays there until the result comes.

        Args:
            total: Time of the attempt, 0 when it was given up.

        """
        if self.done_steps:
            view = self.running(total)
            SCREEN.live(partial(draw_running, view))
            SCREEN.settle(partial(plain_running, view))
        elif total and SCREEN.region:
            self.print_timer(total, self.shown_style)

    async def stopwatch(self) -> None:
        """
        Display a running stopwatch timer until solve is completed.

        Updates the terminal display with the current elapsed time, applying
        color-coded styles based on time thresholds (5s, 10s, 15s, etc.).
        Optionally plays metronome beeps at configured intervals. Runs until
        the solve_completed_event is set, and ends the moment it is.
        """
        self.clear_line(full=True)
        self.init_step_tracking()
        self.done_steps.clear()
        self.shown_style = ''

        tempo_elapsed = 0
        style = 'timer_base'

        with self.hidden_cursor():
            while not self.solve_completed_event.is_set():
                elapsed_time = time.perf_counter_ns() - self.start_time
                elapsed_seconds = elapsed_time / SECOND
                new_tempo = int(elapsed_time / (SECOND * self.metronome or 1))

                style = next(
                    (s for t, s in STYLE_THRESHOLDS if elapsed_seconds > t),
                    'timer_base',
                )

                if tempo_elapsed != new_tempo:
                    tempo_elapsed = new_tempo
                    if self.metronome:
                        SOUND_PLAYER.metronome_tick()

                self.check_and_print_steps(elapsed_time, style)
                self.print_timer(elapsed_time, style)

                # A frame waits for the completion rather than sleeping:
                # the stop is seen at once, not up to one REFRESH later
                with suppress(TimeoutError):
                    await asyncio.wait_for(
                        self.solve_completed_event.wait(), REFRESH,
                    )

        total = self.end_time - self.start_time
        self.check_and_print_steps(total, style, final=True)
        self.print_stopped(total)
