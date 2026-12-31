"""
A pseudo terminal to run term-timer in, and to read its screen.

The tests of the losses and the captures of the screen need the real
program, in a process of its own, with a keyboard and a screen. The
screen is emulated just enough for what term-timer writes: rewinds,
moves of the cursor, the region kept out of the scrolling, colors, titles
and links. A window changing its size folds its lines the way kitty does.
"""
import codecs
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
from types import MappingProxyType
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

# A code, or a text without any
PIECES: Final = re.compile(
    r'\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)'
    r'|\x1b\[(?P<values>[0-9;?]*)(?P<name>[a-zA-Z])'
    r'|\x1b(?P<short>[78])'
    # A code cut by the kernel, or unknown
    r'|\x1b(?:\[[0-9;?]*|\][^\x07\x1b]*)?(?=[\x00-\x1f])(?!\x1b\\)'
    r'|\x1b[^\[\]78\x00-\x1f]'
    r'|(?P<text>[^\x00-\x1f]+)'
    r'|(?P<control>[\x00-\x1a\x1c-\x1f])',
)

# Rows and columns a code moves the cursor by, for one
MOVES: Final = MappingProxyType({
    'A': (-1, 0), 'B': (1, 0), 'C': (0, 1), 'D': (0, -1),
})

CURSOR_ASKED: Final = b'\x1b[6n'

CURSOR_SHOWN: Final = '\x1b[?25h'

CURSOR_HIDDEN: Final = '\x1b[?25l'


class Line:
    """A row of the screen, and whether the next one goes on with it."""

    def __init__(self) -> None:
        """Start blank."""
        self.cells: list[str] = []
        self.folded = False

    def put(self, column: int, char: str, width: int) -> None:
        """
        Write a character over what is there.

        Args:
            column: Where.
            char: The character.
            width: Its columns.

        """
        missing = column + width - len(self.cells)
        self.cells.extend(' ' * missing)
        self.cells[column:column + width] = [char, *[''] * (width - 1)]


class Emulator:
    """What a terminal shows of what it is written."""

    def __init__(self, rows: int = ROWS, columns: int = COLUMNS) -> None:
        """
        Open a blank terminal.

        Args:
            rows: Its height.
            columns: Its width.

        """
        self.rows = rows
        self.columns = columns
        self.history: list[Line] = []
        self.screen = [Line() for _ in range(rows)]
        self.row = 0
        # As many as there are columns after a full row, folded or not by
        # the next character
        self.column = 0
        self.saved = (0, 0)
        self.top = 0
        self.bottom = rows - 1
        self.wrap = True
        self.cursor = True
        self.pending = ''
        # Rows told to whoever asked where the cursor is
        self.answers: list[int] = []

    def feed(self, text: str) -> None:
        """
        Show what is written.

        Args:
            text: Any part of it, codes cut anywhere included.

        """
        text = self.pending + text
        place = 0
        while match := PIECES.match(text, place):
            place = match.end()
            if match['text']:
                self.type(match['text'])
            elif match['control']:
                self.control(match['control'])
            elif match['short']:
                self.keep(restored=match['short'] == '8')
            elif match['name']:
                self.obey(match['name'], match['values'])
        self.pending = text[place:]

    def type(self, text: str) -> None:
        """
        Write at the cursor.

        Args:
            text: The text, without any code.

        """
        if text.isascii() and self.column + len(text) <= self.columns:
            # The usual case, by far
            line = self.screen[self.row]
            missing = self.column - len(line.cells)
            line.cells.extend(' ' * missing)
            line.cells[self.column:self.column + len(text)] = text
            self.column += len(text)
            return
        for char in text:
            width = cell_len(char)
            if not width:
                continue
            if self.column + width > self.columns:
                if self.wrap:
                    self.screen[self.row].folded = True
                    self.feed_line()
                    self.column = 0
                else:
                    self.column = self.columns - width
            self.screen[self.row].put(self.column, char, width)
            self.column += width

    def control(self, char: str) -> None:
        """
        Follow a control character.

        Args:
            char: The character.

        """
        if char == '\n':
            self.screen[self.row].folded = False
            self.feed_line()
            self.column = 0
        elif char == '\r':
            self.column = 0
        elif char == '\b':
            self.column = max(min(self.column, self.columns - 1) - 1, 0)

    def feed_line(self) -> None:
        """Go one row down, the region scrolling at its bottom."""
        if self.row != self.bottom:
            self.row = min(self.row + 1, self.rows - 1)
            return
        line = self.screen.pop(self.top)
        if not self.top:
            self.history.append(line)
        self.screen.insert(self.bottom, Line())

    def keep(self, *, restored: bool) -> None:
        """
        Save the cursor, or put it back.

        Args:
            restored: Whether it is put back.

        """
        if restored:
            self.row, self.column = self.saved
            self.row = min(self.row, self.rows - 1)
        else:
            self.saved = (self.row, self.column)

    def obey(self, name: str, values: str) -> None:
        """
        Follow a code.

        Args:
            name: The letter ending it.
            values: Its numbers.

        """
        if name in 'hl':
            if values == '?7':
                self.wrap = name == 'h'
            elif values == '?25':
                self.cursor = name == 'h'
            return

        numbers = [int(number or 0) for number in values.split(';')] \
            if values and '?' not in values else [0]
        first = max(numbers[0], 1)
        if name in MOVES:
            rows, columns = MOVES[name]
            inside = self.top <= self.row <= self.bottom
            low, high = (
                (self.top, self.bottom) if inside else (0, self.rows - 1)
            )
            self.row = max(low, min(self.row + rows * first, high))
            self.column = max(
                0, min(self.column + columns * first, self.columns - 1),
            )
        elif name == 'G':
            self.column = min(first, self.columns) - 1
        elif name == 'H':
            self.row = min(first, self.rows) - 1
            self.column = min(max(numbers[-1], 1), self.columns) - 1 \
                if len(numbers) > 1 else 0
        elif name == 'r':
            self.top = first - 1
            self.bottom = (
                numbers[1] if len(numbers) > 1 else self.rows
            ) - 1
            self.row = self.column = 0
        elif name == 'n' and first == 6:
            self.answers.append(self.row + 1)
        elif name in 'JK':
            self.erase(numbers[0], below=name == 'J')

    def erase(self, mode: int, *, below: bool) -> None:
        """
        Erase the end of the row, or the whole of it.

        Args:
            mode: 0 from the cursor, 2 for everything.
            below: Whether the rows under it are erased too.

        """
        line = self.screen[self.row]
        # The cursor waiting after a full row is on its last column
        start = 0 if mode else min(self.column, self.columns - 1)
        del line.cells[start:]
        line.folded = False
        if below:
            for index in range(0 if mode else self.row + 1, self.rows):
                self.screen[index] = Line()

    def resize(self, rows: int, columns: int) -> None:
        """
        Change the size of the window.

        The lines are folded again, the last ones stay on the screen. Only
        a cursor under everything written follows them, the region is
        forgotten and the saved cursor stays where it was.

        Args:
            rows: The new height.
            columns: The new width.

        """
        used = max(
            (i for i, line in enumerate(self.screen) if line.cells),
            default=-1,
        )
        last = self.row >= used
        used = max(used, self.row)
        whole: list[list[str]] = [[]]
        for line in [*self.history, *self.screen[:used + 1]]:
            whole[-1].extend(line.cells)
            if not line.folded:
                whole.append([])
        lines: list[Line] = []
        for cells in whole[:-1]:
            for start in range(0, max(len(cells), 1), columns):
                line = Line()
                line.cells = cells[start:start + columns]
                line.folded = start + columns < len(cells)
                lines.append(line)

        # What scrolled away does not come back
        kept = max(1, min(rows, len(lines) - len(self.history)))
        self.history = lines[:-kept]
        self.screen = lines[-kept:]
        self.screen.extend(Line() for _ in range(rows - kept))
        self.row = kept - 1 if last else min(self.row, rows - 1)
        self.column = min(self.column, columns - 1)
        self.rows, self.columns = rows, columns
        self.top, self.bottom = 0, rows - 1

    @property
    def visible(self) -> list[str]:
        """The rows on the screen, the blank ones included."""
        return [''.join(line.cells).rstrip() for line in self.screen]

    @property
    def lines(self) -> list[str]:
        """The history and the screen, up to the last row used."""
        visible = self.visible
        used = max(
            (index for index, line in enumerate(visible) if line),
            default=0,
        )
        return [
            *(''.join(line.cells).rstrip() for line in self.history),
            *visible[:max(used, self.row) + 1],
        ]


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
        self.initial = termios.tcgetattr(self.master)
        self.data = bytearray()
        # Drawn by whoever looks, and by the thread reading once the
        # program asks something
        self.lock = threading.RLock()
        self.emulator = Emulator()
        self.decoder = codecs.getincrementaldecoder('utf-8')('replace')
        self.drawn = 0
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
            if CURSOR_ASKED in data:
                self.answer()

    def answer(self) -> None:
        """Tell the program where its cursor is, as a terminal does."""
        with self.lock:
            self.draw()
            for row in self.emulator.answers:
                self.press(f'\x1b[{ row };1R')
            self.emulator.answers.clear()

    @property
    def output(self) -> str:
        """All that was written, as it was."""
        return bytes(self.data).decode('utf-8', 'replace')

    @property
    def lines(self) -> list[str]:
        """The screen as it is now, with its history."""
        with self.lock:
            self.draw()

            return self.emulator.lines

    def draw(self) -> None:
        """Show what was written since the last look."""
        end = len(self.data)
        self.emulator.feed(
            self.decoder.decode(bytes(self.data[self.drawn:end])),
        )
        self.drawn = end

    @property
    def text(self) -> str:
        """The screen as it is now, in one text."""
        return '\n'.join(self.lines)

    def resize(self, rows: int, columns: int) -> None:
        """
        Change the size of the window.

        Args:
            rows: The new height.
            columns: The new width.

        """
        with self.lock:
            self.draw()
            self.emulator.resize(rows, columns)
            termios.tcsetwinsize(self.slave, (rows, columns))

    @property
    def clean(self) -> bool:
        """Tell whether the terminal is as the program found it."""
        # From this side: macOS takes the other one back from everyone when
        # the program it belongs to ends
        settings: list[Any] = termios.tcgetattr(self.master)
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
