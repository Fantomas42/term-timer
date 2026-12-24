"""The terminal, held for a session or for all the steps of a routine."""
import asyncio
import logging
import signal
import sys
from collections.abc import Callable
from collections.abc import Generator
from contextlib import AbstractContextManager
from contextlib import contextmanager
from typing import Any

from term_timer.client.keyboard import Key
from term_timer.client.keyboard import Keyboard

logger = logging.getLogger(__name__)


class HeldTerminal:
    """What ends properly whatever holds the terminal, and gives it back."""

    def __init__(self) -> None:
        """Prepare, the terminal being untouched yet."""
        # The signal that ended it, 0 without one
        self.signal = 0
        self.task: asyncio.Task[Any] | None = None

    @contextmanager
    def held(
            self,
            typed: Callable[[Key], None],
            pinned: AbstractContextManager[None],
    ) -> Generator[None]:
        """
        Hold the terminal, a signal cancelling the current task meanwhile.

        Args:
            typed: What to do of a key.
            pinned: What pins the bottom of the screen.

        Yields:
            None, for as long as it is held.

        """
        self.task = asyncio.current_task()
        self.watch_signals()
        try:
            # The bar inside the keys, for Ctrl+Z to give both back
            with Keyboard(typed, self.on_hang_up), pinned:
                yield
        finally:
            self.ignore_signals()

    def watch_signals(self) -> None:
        """Leave properly when told to, or when the window closes."""
        if sys.platform == 'win32':
            return

        loop = asyncio.get_running_loop()
        for number in (signal.SIGTERM, signal.SIGHUP):
            loop.add_signal_handler(number, self.interrupt, number)

    @staticmethod
    def ignore_signals() -> None:
        """Give the signals back."""
        if sys.platform == 'win32':
            return

        loop = asyncio.get_running_loop()
        for number in (signal.SIGTERM, signal.SIGHUP):
            loop.remove_signal_handler(number)

    def interrupt(self, number: int) -> None:
        """
        Leave, as a Ctrl+C does.

        Args:
            number: The signal received.

        """
        logger.info('Signal %d received', number)
        self.signal = number
        if self.task is not None:
            self.task.cancel()

    def on_hang_up(self) -> None:
        """Leave a terminal that is gone."""
        self.interrupt(1)
