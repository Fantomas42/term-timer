"""Inspection countdown functionality for timed solves."""
import asyncio
import time
from typing import TYPE_CHECKING

from term_timer.constants import REFRESH
from term_timer.constants import SECOND
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.running import draw_inspection
from term_timer.interface.screens.running import inspection_colour
from term_timer.interface.sounds import SOUND_PLAYER

if TYPE_CHECKING:
    from collections.abc import Iterator
    from contextlib import contextmanager

    from rich.text import Text

    from term_timer.interface.design.theme import TerminalTheme


class Inspecter:
    """Mixin providing inspection countdown functionality for timed solves."""

    if TYPE_CHECKING:
        # Methods of the class using the mixin
        def clear_line(self, *, full: bool) -> None:
            """Clear the current terminal line."""
            ...

        @contextmanager
        def hidden_cursor(self) -> Iterator[None]:
            """Hide the terminal cursor for the duration of a redraw."""
            ...

    def __init__(self) -> None:
        """
        Initialize the inspection countdown with default values.

        Set up the countdown timer at 0 seconds and create an asyncio Event
        for signaling when inspection is completed.
        """
        super().__init__()

        self.countdown: int = 0
        # Seconds of a whole inspection, one taken back having less left
        self.inspection_length: float = 0

        self.inspection_completed_event = asyncio.Event()

    def draw_countdown(  # ruff: ignore[unused-self]
            self,
            left: float,
            length: float,
            clock: str,
            theme: 'TerminalTheme',
            width: int,
    ) -> 'list[Text]':
        """
        Draw the countdown.

        Args:
            left: Seconds left.
            length: Seconds it lasts.
            clock: What is left, as it is written.
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines.

        """
        return draw_inspection(left, length, clock, theme, width)

    async def inspection(self) -> None:
        """
        Run the inspection countdown timer with visual feedback.

        Display a countdown timer in the terminal that updates in real-time,
        showing the remaining inspection time over its bar. The display
        changes color as time decreases (normal -> caution -> warning) and
        emits beeps at 2, 1, and 0 seconds remaining. Continue until the
        inspection_completed_event is set.

        The timer format shows seconds with 2 decimal places and updates at
        the REFRESH rate for smooth countdown display. The frame and the bar
        are only drawn again when they change.
        """
        self.clear_line(full=True)

        state = 0
        display_width = len(str(int(self.countdown))) + 3  # digits + ".XX"
        length = max(self.inspection_length, self.countdown)
        shown: tuple[str, int] | None = None
        left, clock = float(length), ''

        def draw(theme: 'TerminalTheme', width: int) -> 'list[Text]':
            # The time as it is now, whoever asks for the drawing
            return self.draw_countdown(left, length, clock, theme, width)

        inspection_start_time = time.perf_counter_ns()

        with self.hidden_cursor():
            while not self.inspection_completed_event.is_set():
                elapsed_time = time.perf_counter_ns() - inspection_start_time
                elapsed_seconds = elapsed_time / SECOND

                remaining_time = self.countdown - elapsed_seconds
                remaining_time_rounded = int(remaining_time // 1)

                if remaining_time_rounded != state:
                    state = remaining_time_rounded
                    if state in {2, 1, 0}:
                        SOUND_PLAYER.la_3()

                left = max(remaining_time, 0.0)
                clock = f'{ left:0{ display_width }.2f}'
                # As many steps as there are columns for the bar, or more
                drawing = (
                    inspection_colour(left),
                    int(left * SCREEN.width / length) if length else 0,
                )
                if drawing == shown:
                    SCREEN.tick(clock)
                else:
                    shown = drawing
                    SCREEN.live(draw, clock)

                await asyncio.sleep(REFRESH)
