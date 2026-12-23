"""Terminal control utilities for cursor and line management."""
from collections.abc import Generator
from contextlib import contextmanager

from term_timer.interface.design.screen import SCREEN

# Columns wiped by a full clear, whatever was written there
LINE_WIDTH = 100


class Terminal:
    """Mixin providing terminal control utilities."""

    @staticmethod
    @contextmanager
    def hidden_cursor() -> Generator[None]:
        """
        Hide the terminal cursor for the duration of a redraw phase.

        In-place displays move the cursor around at every frame, which reads
        as flickering. Hiding it while such a display is running removes the
        motion entirely. The cursor is restored on any exit, including
        exceptions and task cancellation.

        Yields:
            None, for the duration of the hidden cursor.

        """
        SCREEN.cursor(visible=False)
        try:
            yield
        finally:
            SCREEN.cursor(visible=True)

    @staticmethod
    def clear_line(*, full: bool) -> None:
        """
        Clear the line redrawn in place.

        During a session it is the living block. Elsewhere it is the one
        the cursor is on, if there is a terminal.

        Args:
            full: Whether to blank it, and not only to go back to its start.

        """
        if SCREEN.region or not SCREEN.drawing:
            SCREEN.live(None)
        else:
            SCREEN.restart_line(blank=LINE_WIDTH if full else 0)

    @staticmethod
    def back(size: int) -> None:
        """Move cursor back by specified number of characters."""
        SCREEN.back(size)

    @staticmethod
    def set_title(title: str) -> None:
        """Set the terminal window title."""
        SCREEN.title(title)
