"""Stopwatch and timer functionality for solve timing."""
import asyncio
import time
from contextlib import suppress
from typing import TYPE_CHECKING

from rich.markup import escape

from term_timer.config import TIMER_MOTTO
from term_timer.constants import GHOST_EMOJI
from term_timer.constants import GHOST_SPLIT_WIDTH
from term_timer.constants import REFRESH
from term_timer.constants import SECOND
from term_timer.constants import STEP_DELTA_WIDTH
from term_timer.formatter import format_duration
from term_timer.formatter import format_ghost_delta
from term_timer.formatter import format_time
from term_timer.interface.sounds import SOUND_PLAYER

if TYPE_CHECKING:
    from collections.abc import Iterator
    from contextlib import contextmanager

    from rich.console import Console as RichConsole

STYLE_THRESHOLDS = (
    (50, 'timer_50'),
    (45, 'timer_45'), (40, 'timer_40'),
    (35, 'timer_35'), (30, 'timer_30'),
    (25, 'timer_25'), (20, 'timer_20'),
    (15, 'timer_15'), (10, 'timer_10'),
    (5, 'timer_05'),
)

# Placeholder of the time, printed once through Rich to collect the style
# codes around it, never shown
TIME_PLACEHOLDER = 'TIME'


class StopWatch:
    """
    Mixin providing stopwatch and timer functionality for solve timing.

    This mixin provides timing functionality for speedcubing solves, including
    a visual stopwatch display that updates in real-time with color-coded time
    thresholds and optional metronome functionality.

    Attributes:
        start_time: Nanosecond timestamp when the solve started.
        end_time: Nanosecond timestamp when the solve ended.
        elapsed_time: Total elapsed time in nanoseconds.
        metronome: Interval in seconds for metronome beeps (0.0 disables).
        solve_started_event: Asyncio event signaling solve start.
        solve_completed_event: Asyncio event signaling solve completion.

    """

    if TYPE_CHECKING:
        # Attributes from Console mixin
        console: RichConsole

        # Methods from State mixin
        def set_state(self, state: str, timestamp: int | None = None) -> None:
            """Set the current state and log the transition."""
            ...

        # Methods from Terminal mixin
        def clear_line(self, *, full: bool) -> None:
            """Clear the current terminal line."""
            ...

        def back(self, size: int) -> None:
            """Move cursor back by specified number of characters."""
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
        self.elapsed_time: int = 0

        self.metronome: float = 0.0
        self.step_width: int = 0

        self.previous_style: str = ''
        self.time_codes: tuple[str, str] | None = None

        self.ghost_emoji: str = GHOST_EMOJI
        self.motto: str = TIMER_MOTTO

        self.solve_started_event = asyncio.Event()
        self.solve_completed_event = asyncio.Event()

    def format_motto(self, style: str) -> str:
        """
        Give the styled motto opening every stopwatch line.

        Args:
            style: Style of the current time threshold.

        Returns:
            The motto wrapped in the style markup.

        """
        return f'[{ style }]{ escape(self.motto) }[/{ style }]'

    def print_step(  # noqa: PLR0913
            self,
            style: str,
            elapsed_time: int,
            step_name: str,
            *,
            delta_time: int | None = None,
            htm: int = 0,
            last: bool = False,
            ghost_split: int | None = None,
    ) -> None:
        """Print a completed step with its time."""
        self.clear_line(full=False)

        padded_name = (
            f'{ step_name:<{ self.step_width }}'
            if self.step_width else step_name
        )
        extras = ''
        if htm:
            extras += f' [htm]{ htm:>2} HTM[/htm]'
        if delta_time is not None:
            delta = f'+{ format_duration(delta_time) }'
            if ghost_split is not None:
                delta = f'{ delta:>{ STEP_DELTA_WIDTH }}'
            extras += f' [green]{ delta }[/green]'
        elif ghost_split is not None:
            # The first step has no delta: hold its column so the ghost
            # segment stays aligned with the following steps.
            extras += ' ' * (STEP_DELTA_WIDTH + 1)

        if ghost_split is not None:
            ghost_delta = elapsed_time - ghost_split
            split = format_duration(ghost_split)
            extras += (
                f'   { self.ghost_emoji }'
                f' [result]{ split:>{ GHOST_SPLIT_WIDTH }}[/result]'
                f' { format_ghost_delta(ghost_delta) }'
            )
            if last:
                verdict = 'WIN' if ghost_delta <= 0 else 'LOSS'
                style_v = verdict.lower()
                extras += f' [{ style_v }]{ verdict }[/{ style_v }]'

        self.console.print(
            self.format_motto(style),
            f'[result]{ format_time(elapsed_time) }[/result]',
            f'[step]{ padded_name }[/step]{ extras }',
        )
        if not last:
            if ghost_split is None:
                SOUND_PLAYER.solve_step()
            elif elapsed_time - ghost_split <= 0:
                SOUND_PLAYER.solve_step_ahead()
            else:
                SOUND_PLAYER.solve_step_behind()

    def init_step_tracking(self) -> None:
        """Prepare the line of a new solve."""
        self.previous_style = ''

    def check_and_print_steps(
            self,
            elapsed_time: int,
            style: str,
            *,
            final: bool = False,
    ) -> None:
        """
        Print the steps done since the last frame, where they are followed.

        Args:
            elapsed_time: Time of the frame.
            style: Style of that time.
            final: Whether the time is stopped.

        """

    def render_time_codes(self) -> tuple[str, str]:
        """
        Give the style codes framing the running time.

        Rendered once by Rich itself, so that the color system, a disabled
        color and the theme stay its decisions, then reused by every frame.

        Returns:
            The codes opening and closing the time, empty without colors.

        """
        if self.time_codes is None:
            self.console.begin_capture()
            self.console.print(f'[result]{ TIME_PLACEHOLDER }[/result]', end='')
            prefix, _, suffix = self.console.end_capture().partition(
                TIME_PLACEHOLDER,
            )
            self.time_codes = (prefix, suffix)

        return self.time_codes

    def print_timer(self, elapsed_time: int, style: str) -> None:
        """
        Print or update the running timer display.

        A new style redraws the whole line through Rich. Otherwise only the
        time changes: the frame rewinds over it and writes it framed by
        codes Rich rendered once, a hundred times cheaper than a Rich print
        at thirty frames per second.
        """
        if style != self.previous_style:
            self.previous_style = style
            self.clear_line(full=False)
            self.console.print(
                self.format_motto(style),
                f'[result]{ format_time(elapsed_time) }[/result]',
                end='',
            )
        else:
            prefix, suffix = self.render_time_codes()
            self.back(9)
            self.console.file.write(
                f'{ prefix }{ format_time(elapsed_time) }{ suffix }',
            )
            self.console.file.flush()

    async def stopwatch(self) -> None:
        """
        Display a running stopwatch timer until solve is completed.

        Updates the terminal display with the current elapsed time, applying
        color-coded styles based on time thresholds (5s, 10s, 15s, etc.).
        Optionally plays metronome beeps at configured intervals. Runs until
        the solve_completed_event is set, and ends the moment it is.
        """
        self.clear_line(full=True)
        self.set_state('solving', self.start_time)
        self.init_step_tracking()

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

        self.check_and_print_steps(
            self.end_time - self.start_time, style, final=True,
        )
        self.set_state('stop', self.end_time)
