"""
A pseudo terminal to run term-timer in, and to read its screen.

The tests of the losses and the captures of the screen need the real
program, in a process of its own, with a keyboard and a screen. The
screen is emulated just enough for what term-timer writes: rewinds,
colors, titles and links.
"""
import io
import os
import pty
import re
import select
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import termios
import threading
import time
from pathlib import Path
from typing import Any
from typing import Final
from typing import override

from rich.cells import cell_len

ROWS: Final = 50

COLUMNS: Final = 120

# Whatever is waited for, a test never hangs longer
PATIENCE: Final = 10.0

ROOT: Final = Path(__file__).parents[2]

PROGRAM: Final = (
    '-c',
    'import sys; from term_timer.scripts.timer import main; sys.exit(main())',
)

ESCAPES: Final = re.compile(
    r'\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)'
    r'|\x1b\[[0-9;?]*[a-zA-Z]',
)

CURSOR_SHOWN: Final = '\x1b[?25h'

CURSOR_HIDDEN: Final = '\x1b[?25l'


def render(output: str, columns: int = COLUMNS) -> list[str]:
    """
    Draw what a terminal would show, its history included.

    Args:
        output: All that was written.
        columns: Width of the terminal.

    Returns:
        The lines, without colors nor trailing spaces.

    """
    lines: list[list[str]] = [[]]
    column = 0

    for char in ESCAPES.sub('', output):
        if char == '\r':
            column = 0
        elif char == '\n':
            lines.append([])
            column = 0
        elif char == '\b':
            column = max(column - 1, 0)
        elif char >= ' ':
            width = cell_len(char)
            if column + width > columns:
                lines.append([])
                column = 0
            line = lines[-1]
            line.extend(' ' * (column + max(width, 1) - len(line)))
            if width:
                line[column] = char
                for extra in range(1, width):
                    line[column + extra] = ''
                column += width

    return [''.join(line).rstrip() for line in lines]


class Watched(io.StringIO):
    """What is written to a terminal."""

    @override
    def isatty(self) -> bool:
        """
        Claim to be a terminal.

        Returns:
            True.

        """
        return True


class PseudoTerminal:
    """A program running in a terminal of its own."""

    def __init__(
            self,
            arguments: list[str],
            home: Path,
            *,
            program: tuple[str, ...] = PROGRAM,
            root: Path = ROOT,
            **variables: str,
    ) -> None:
        """
        Start the program.

        Args:
            arguments: Its command line.
            home: The directory standing for ``~/.term_timer``.
            program: What Python runs.
            root: Where the code is.
            variables: Environment variables to add.

        """
        # Its own size counts, not the one xdist gives to its workers
        environment = {
            name: value for name, value in os.environ.items()
            if not name.startswith('TERM_TIMER_')
            and name not in {'COLUMNS', 'LINES'}
        }
        environment.update({
            'TERM_TIMER_HOME': str(home),
            'TERM_TIMER_NO_BANNER': '1',
            'TERM_TIMER_SOUND': 'off',
            'TERM_TIMER_UNIT': 'term-timer-test.service',
            'TERM': 'xterm-256color',
            'COLORTERM': 'truecolor',
            'PYTHONPATH': str(root),
            **variables,
        })

        self.master, self.slave = pty.openpty()
        termios.tcsetwinsize(self.slave, (ROWS, COLUMNS))
        self.initial = termios.tcgetattr(self.slave)
        self.data = bytearray()
        self.closing = threading.Event()

        self.process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, *program, *arguments],
            stdin=self.slave, stdout=self.slave, stderr=self.slave,
            env=environment, cwd=root, start_new_session=True,
            preexec_fn=self.own_terminal,  # ruff: ignore[subprocess-popen-preexec-fn]
        )
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def own_terminal(self) -> None:
        """Make the terminal the one of the program, for its Ctrl+C."""
        import fcntl  # ruff: ignore[import-outside-top-level]

        fcntl.ioctl(self.slave, termios.TIOCSCTTY, 0)

    def read(self) -> None:
        """Gather what the program writes, until the terminal closes."""
        while not self.closing.is_set():
            # A thread blocked in a read would keep the terminal open
            if not select.select([self.master], [], [], 0.02)[0]:
                continue
            try:
                data = os.read(self.master, 65536)
            except OSError:
                return
            if not data:
                return
            self.data.extend(data)

    @property
    def output(self) -> str:
        """All that was written, as it was."""
        return bytes(self.data).decode('utf-8', 'replace')

    @property
    def lines(self) -> list[str]:
        """The screen as it is now, with its history."""
        return render(self.output)

    @property
    def text(self) -> str:
        """The screen as it is now, in one text."""
        return '\n'.join(self.lines)

    @property
    def clean(self) -> bool:
        """Tell whether the terminal is as the program found it."""
        settings: list[Any] = termios.tcgetattr(self.slave)
        output = self.output

        return settings == self.initial and (
            output.rfind(CURSOR_SHOWN) >= output.rfind(CURSOR_HIDDEN)
        )

    def wait(
            self, text: str, *, count: int = 1, patience: float = PATIENCE,
    ) -> str:
        """
        Wait for something to be on the screen.

        Args:
            text: What is waited for.
            count: How many times it must be there.
            patience: Seconds left to the program.

        Returns:
            The screen.

        Raises:
            AssertionError: It never came.

        """
        deadline = time.monotonic() + patience
        while time.monotonic() < deadline:
            screen = self.text
            if screen.count(text) >= count:
                return screen
            if self.process.poll() is not None:
                time.sleep(0.1)
                screen = self.text
                if screen.count(text) >= count:
                    return screen
                break
            time.sleep(0.01)

        msg = f'{ text!r } never came { count } time(s) in:\n{ self.text }'
        raise AssertionError(msg)

    def press(self, keys: str) -> None:
        """
        Press keys.

        Args:
            keys: What the keyboard sends.

        """
        os.write(self.master, keys.encode())

    def leave(self, patience: float = PATIENCE) -> int:
        """
        Wait for the program to end by itself.

        Args:
            patience: Seconds left to it.

        Returns:
            Its exit code.

        Raises:
            AssertionError: It is still there.

        """
        try:
            code = self.process.wait(patience)
        except subprocess.TimeoutExpired:
            msg = f'The program does not end:\n{ self.text }'
            raise AssertionError(msg) from None
        # Its last words may still be on their way
        time.sleep(0.1)

        return code

    def kill(self) -> None:
        """Kill the program, leaving it no word."""
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGKILL)
        self.process.wait()

    def signal(self, number: int) -> None:
        """
        Send a signal to the program.

        Args:
            number: The signal.

        """
        self.process.send_signal(number)

    def hang_up(self) -> None:
        """Close the window of the terminal."""
        self.closing.set()
        self.reader.join()
        os.close(self.slave)
        os.close(self.master)
        self.slave = self.master = -1

    def close(self) -> None:
        """Leave nothing behind."""
        self.kill()
        self.closing.set()
        self.reader.join()
        for descriptor in (self.slave, self.master):
            if descriptor >= 0:
                os.close(descriptor)
        self.slave = self.master = -1
