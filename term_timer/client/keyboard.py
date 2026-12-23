"""Keys of the terminal, dated as they are pressed."""
import asyncio
import logging
import os
import re
import signal
import sys
import time
from collections.abc import Callable
from types import TracebackType
from typing import Any
from typing import Final
from typing import NamedTuple
from typing import Self

from term_timer.constants import ESCAPE_CHAR
from term_timer.interface.design.screen import SCREEN

is_windows = sys.platform in {'win32', 'cygwin'}

if is_windows:
    import msvcrt  # type: ignore[import-not-found,unused-ignore]
else:
    import termios

logger = logging.getLogger(__name__)

# What the terminal answers when it is asked where the cursor is, always on
# the first column: F3 with a modifier looks the same on the others
CURSOR_PLACE: Final = re.compile(r'\x1b\[(\d+);1R')

# Between two looks at the keyboard of Windows, which tells nothing
POLL_DELAY: Final = 0.01


class Key(NamedTuple):
    """A key, and when it was pressed."""

    char: str
    clock: int


class Keyboard:
    """
    Keys pressed in the terminal, one by one and without an echo.

    The terminal is taken once for the whole session, and given back
    whatever happens. A key is dated when it is read, on the clock the
    moves of the cube are dated with.
    """

    def __init__(
            self,
            pressed: Callable[[Key], None],
            closed: Callable[[], None],
    ) -> None:
        """
        Prepare to listen, the terminal being untouched yet.

        Args:
            pressed: What to do of a key.
            closed: What to do when the terminal is gone.

        """
        self.pressed = pressed
        self.closed = closed
        self.descriptor = sys.stdin.fileno()
        self.settings: list[Any] = []
        self.suspends = False
        self.poll: asyncio.TimerHandle | None = None

    def __enter__(self) -> Self:
        """
        Take the terminal.

        Returns:
            The keyboard.

        """
        if is_windows:
            self.look()
            return self

        settings = termios.tcgetattr(self.descriptor)
        # A client killed outright left them off: what is given back at
        # the end is a terminal one can type in
        settings[3] |= termios.ICANON | termios.ECHO
        self.settings = settings

        self.silence()
        loop = asyncio.get_running_loop()
        loop.add_reader(self.descriptor, self.read)
        SCREEN.listened = True
        # Ignored by whoever has no way to resume a program
        self.suspends = signal.getsignal(signal.SIGTSTP) != signal.SIG_IGN
        if self.suspends:
            loop.add_signal_handler(signal.SIGTSTP, self.suspend)

        return self

    def silence(self) -> None:
        """Take the keys one by one, without an echo."""
        silent = termios.tcgetattr(self.descriptor)
        silent[3] &= ~(termios.ICANON | termios.ECHO)
        # Ctrl+Z would drop what the terminal has not read yet, the code
        # giving it back to the shell cut in its middle
        silent[3] |= termios.NOFLSH
        termios.tcsetattr(self.descriptor, termios.TCSAFLUSH, silent)

    def give_back(self) -> None:
        """Give the terminal back as it was."""
        try:
            # What was typed without an answer is not for the shell
            termios.tcsetattr(
                self.descriptor, termios.TCSAFLUSH, self.settings,
            )
        except (OSError, termios.error) as failure:
            logger.info('The terminal is gone: %s', failure)

    def suspend(self) -> None:
        """
        Stop there on Ctrl+Z, the shell finding a terminal to type in.

        The next line runs once the shell resumes the program.
        """
        loop = asyncio.get_running_loop()
        with SCREEN.released():
            self.give_back()
            loop.remove_signal_handler(signal.SIGTSTP)
            signal.raise_signal(signal.SIGTSTP)
            loop.add_signal_handler(signal.SIGTSTP, self.suspend)
            # Resumed in the background, it stops here until it is not
            self.silence()

    def __exit__(
            self,
            kind: type[BaseException] | None,
            error: BaseException | None,
            trace: TracebackType | None,
    ) -> None:
        """Give the terminal back."""
        if is_windows:
            if self.poll is not None:
                self.poll.cancel()
            return

        SCREEN.listened = False
        loop = asyncio.get_running_loop()
        loop.remove_reader(self.descriptor)
        if self.suspends:
            loop.remove_signal_handler(signal.SIGTSTP)
        self.give_back()

    def read(self) -> None:
        """Read what was typed."""
        clock = time.perf_counter_ns()
        try:
            data = os.read(self.descriptor, 1024)
        except OSError as error:
            logger.info('The terminal cannot be read: %s', error)
            data = b''

        if not data:
            asyncio.get_running_loop().remove_reader(self.descriptor)
            self.closed()
            return

        self.press(data.decode('utf-8', errors='replace'), clock)

    def press(self, text: str, clock: int) -> None:
        """
        Sort the keys out of what was typed.

        Args:
            text: What the terminal sent at once.
            clock: When it did.

        """
        for row in CURSOR_PLACE.findall(text):
            if SCREEN.region:
                SCREEN.region.locate(int(row))
        text = CURSOR_PLACE.sub('', text)
        if not text:
            return

        # An arrow is an escape followed by more: one key, that quits
        # nothing
        chars = [text] if text.startswith(ESCAPE_CHAR) else list(text)
        for char in chars:
            logger.info('Key %r at %d', char, clock)
            self.pressed(Key(char, clock))

    def look(self) -> None:
        """Look for a key, again and again."""
        while msvcrt.kbhit():  # type: ignore[attr-defined,unused-ignore]
            char = msvcrt.getch()  # type: ignore[attr-defined,unused-ignore]
            self.press(
                char.decode('utf-8', errors='replace'),
                time.perf_counter_ns(),
            )
        self.poll = asyncio.get_running_loop().call_later(
            POLL_DELAY, self.look,
        )
