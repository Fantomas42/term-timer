"""
The door: the only module writing to the terminal.

It knows whether someone is watching or whether the output goes to a file,
and it can be called from any thread, the one of the sounds included.
"""
import os
import select
import sys
import threading
from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Iterable
from contextlib import contextmanager
from typing import Final
from typing import TextIO

from rich.console import Console
from rich.text import Text

from term_timer.interface.design.bricks.message import LIGHTS
from term_timer.interface.design.bricks.text import CONTROLS
from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import cut
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.design.theme import current_theme

# What Rich exits with too, when the reader of a pipe leaves
READER_GONE: Final = 1


def watched(stream: TextIO) -> bool:
    """
    Tell whether a stream is a terminal, whatever the environment claims.

    Returns:
        True when someone is watching.

    """
    try:
        return stream.isatty()
    except ValueError:
        # Closed, at the end of the process
        return False


class Screen:
    """What is written to the terminal, one write at a time."""

    def __init__(self, console: Console | None = None) -> None:
        """
        Open the door, without writing anything.

        Args:
            console: What turns the lines into colours, following the
                terminal and the environment by default.

        """
        self.console = console or Console(highlighter=None)
        self.notices = Console(highlighter=None, stderr=True)
        self.lock = threading.RLock()
        # Columns of the message waiting to be erased
        self.waited = 0

    @property
    def drawing(self) -> bool:
        """
        Whether screens are drawn, or given as plain text.

        A terminal, or an output the environment wants to be taken for one
        with ``FORCE_COLOR``.
        """
        return self.console.is_terminal

    @property
    def width(self) -> int:
        """Columns of the terminal, as they are now."""
        return self.console.width

    def show(self, lines: Iterable[Content]) -> None:
        """
        Write lines, the terminal folding none of them.

        Args:
            lines: Lines of the bricks, or of the plain text.

        """
        texts = [
            Text(line) if isinstance(line, str) else line for line in lines
        ]
        with self.lock:
            self.erase()
            if texts:
                self.console.print(Text('\n').join(texts), soft_wrap=True)

    def present(
            self,
            draw: Callable[[TerminalTheme, int], Iterable[Content]],
            plain: Callable[[], Iterable[Content]],
    ) -> None:
        """
        Show a screen, or the same data as plain text when redirected.

        Args:
            draw: The screen, for a theme and a width.
            plain: The plain text, which has no width.

        """
        self.show(
            draw(current_theme(), self.width) if self.drawing else plain(),
        )

    @contextmanager
    def waiting(self, content: Content) -> Generator[None]:
        """
        Say what is under way, for as long as it lasts.

        On the error output, so that it never ends in a file, and only when
        someone is watching. It is erased at the end, or by the first lines
        shown meanwhile.

        Args:
            content: The message, cut to a single line.

        Yields:
            None, for the duration of the wait.

        """
        with self.lock:
            if watched(sys.stderr):
                self.erase()
                theme = current_theme()
                # The last column is left alone: some terminals fold there
                line = cut(
                    paint(theme, LIGHTS['wait'], content),
                    self.notices.width - 1,
                )
                self.waited = line.cell_len
                self.notices.print(line, end='', soft_wrap=True)
        try:
            yield
        finally:
            with self.lock:
                self.erase()

    def erase(self) -> None:
        """Erase the message of a wait, if there is one."""
        if self.waited:
            sys.stderr.write(f'\r{ " " * self.waited }\r')
            sys.stderr.flush()
            self.waited = 0

    def write(self, text: str, *, flush: bool = False) -> None:
        """
        Write a text as it is, for the lines redrawn in place.

        Args:
            text: The text, its terminal codes included.
            flush: Whether to send it now, and not with the next one.

        """
        with self.lock:
            sys.stdout.write(text)
            if flush:
                sys.stdout.flush()

    def command(self, code: str) -> None:
        """
        Send a code at once, when the output is a terminal.

        Args:
            code: The code, which has no place in a file.

        """
        if watched(sys.stdout):
            self.write(code, flush=True)

    def title(self, title: str) -> None:
        """
        Name the window.

        Args:
            title: The name, whatever it holds.

        """
        name = CONTROLS.sub(' ', title).replace('\n', ' ')
        self.command(f'\033]0;{ name }\007')

    def cursor(self, *, visible: bool) -> None:
        """
        Show or hide the cursor.

        Args:
            visible: Whether it is seen.

        """
        self.command('\033[?25h' if visible else '\033[?25l')

    def back(self, columns: int) -> None:
        """
        Bring the cursor back, without sending anything yet.

        Args:
            columns: How far.

        """
        self.write('\b' * columns)

    def restart_line(self, *, blank: int = 0) -> None:
        """
        Bring the cursor back to the start of its line.

        Args:
            blank: Columns to blank on the way, which is then sent at once.

        """
        self.write(
            f'\r{ " " * blank }\r' if blank else '\r', flush=bool(blank),
        )

    def ring(self) -> None:
        """Ring the bell at once, even when the output is redirected."""
        with self.lock:
            for stream in (sys.stdout, sys.stderr):
                if watched(stream):
                    stream.write('\a')
                    stream.flush()
                    return


def pipe_broken() -> bool:
    """
    Tell whether the output is a pipe nobody reads any more.

    A write too large for the buffer is lost with its error: the next flush
    has nothing to send, and says nothing.

    Returns:
        True when the other end is closed.

    """
    poll = getattr(select, 'poll', None)
    if poll is None:
        return False
    try:
        output = sys.stdout.fileno()
    except OSError:
        # Written to memory
        return False
    poller = poll()
    poller.register(output, 0)

    return any(event & select.POLLERR for _, event in poller.poll(0))


def reader_gone(*, failed: bool) -> bool:
    """
    Tell whether what reads the output left, and stop writing to it.

    Args:
        failed: Whether a write already failed somewhere.

    Returns:
        True when the output is closed at the other end.

    """
    try:
        sys.stdout.flush()
    except BrokenPipeError:
        pass
    else:
        if not failed or not pipe_broken():
            return False

    # Python writes what is left when it exits: it has to go somewhere
    nowhere = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere, sys.stdout.fileno())
    os.close(nowhere)

    return True


@contextmanager
def piped() -> Generator[None]:
    """
    End a command in silence when its reader leaves, as ``head`` does.

    A pipe broken elsewhere, the one of the daemon for instance, remains
    an error.

    Yields:
        None, for the duration of the command.

    Raises:
        SystemExit: The reader left.
        BrokenPipeError: Another pipe is broken.

    """
    try:
        yield
    except (BrokenPipeError, SystemExit) as error:
        if reader_gone(failed=isinstance(error, BrokenPipeError)):
            raise SystemExit(READER_GONE) from None
        raise
    if reader_gone(failed=False):
        raise SystemExit(READER_GONE)


SCREEN: Final = Screen()
