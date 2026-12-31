"""
The door: the only module writing to the terminal.

It knows whether someone is watching or whether the output goes to a file,
and it can be called from any thread, the one of the sounds included.

During a session, it keeps the last rows of the terminal out of its
scrolling, for the keys and the status bar: see ``Region``.
"""
import asyncio
import io
import logging
import os
import re
import select
import signal
import sys
import threading
from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Iterable
from collections.abc import Sequence
from contextlib import contextmanager
from contextlib import nullcontext
from contextlib import redirect_stderr
from contextlib import redirect_stdout
from functools import partial
from typing import Any
from typing import Final
from typing import NamedTuple
from typing import TextIO
from typing import cast
from typing import override

from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from term_timer.interface.design.bricks.message import LIGHTS
from term_timer.interface.design.bricks.text import CONTROLS
from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import cut
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.design.theme import current_theme

logger = logging.getLogger(__name__)

type Drawing = Callable[[TerminalTheme, int], Iterable[Content]]

# What Rich exits with too, when the reader of a pipe leaves
READER_GONE: Final = 1

# Under that height, the bar would take the place of the session
MINIMUM_ROWS: Final = 10

# Rows always left to the session, however many keys are offered
SESSION_ROWS: Final = 5

# Rows left above what lives while the size changes, where there are some
MARGIN: Final = 2

# Size of a terminal which does not tell its own
UNKNOWN_SIZE: Final = os.terminal_size((80, 24))

# The terminal shows a whole frame at once, where it knows how to
FRAME: Final = '\x1b[?2026h'
FRAME_END: Final = '\x1b[?2026l'
WRAP: Final = '\x1b[?7h'
WRAP_OFF: Final = '\x1b[?7l'
CURSOR: Final = '\x1b[?25h'
CURSOR_OFF: Final = '\x1b[?25l'
SAVE: Final = '\x1b7'
RESTORE: Final = '\x1b8'
# Asks for the place of the cursor, which comes as if it was typed
WHERE: Final = '\x1b[6n'
ERASE_BELOW: Final = '\r\x1b[J'
ERASE_LINE: Final = '\x1b[2K'
ERASE_RIGHT: Final = '\x1b[K'
# Setting the region sends the cursor to the first row
WHOLE_REGION: Final = f'{ SAVE }\x1b[r{ RESTORE }'

# Codes a painted text can hold: the colours, the links and the titles
CODES: Final = re.compile(
    r'\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[a-zA-Z]',
)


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


def move(rows: int) -> str:
    """
    Move the cursor up or down, on the same column.

    Args:
        rows: How far, up when negative.

    Returns:
        The code, empty when there is nowhere to go.

    """
    if not rows:
        return ''

    return f'\x1b[{ abs(rows) }{ "B" if rows > 0 else "A" }'


def last_text(tail: str) -> str:
    """
    Forget what was written over, in a line not ended yet.

    Args:
        tail: The line, with its carriage returns.

    Returns:
        What has to be written to see the same, empty for a blank line.

    """
    kept: list[str] = []
    width = -1
    for part in reversed(tail.split('\r')):
        columns = cell_len(CODES.sub('', part))
        if columns > width:
            kept.insert(0, part)
            width = columns
    line = '\r'.join(kept)

    return line if CODES.sub('', line).strip() else ''


# Control characters moving the cursor down
NOT_MEASURED: Final = {0x0b: ' ', 0x0c: ' ', 0x85: ' '}


class Row(NamedTuple):
    """A painted line, and the columns it takes."""

    code: str
    width: int

    def height(self, columns: int) -> int:
        """
        Count the rows it takes, once folded by the terminal.

        Args:
            columns: Width of the terminal.

        Returns:
            At least one.

        """
        return max(1, -(-self.width // columns))

    def over(self, columns: int) -> str:
        """
        Write it over another one.

        Args:
            columns: Width of the terminal.

        Returns:
            Its code, the end of the former one being erased. Nothing is
            left to erase after a full row, and its last column would be.

        """
        full = self.width and self.width % columns == 0

        return self.code if full else f'{ self.code }{ ERASE_RIGHT }'


def tidy(text: str) -> str:
    """
    Replace what moves the cursor by a number of columns nobody knows.

    Args:
        text: A text written by someone else, its codes included.

    Returns:
        The text, its tabulations being spaces.

    """
    return text.translate(NOT_MEASURED).expandtabs()


def written(line: str) -> Row:
    """
    Measure a line someone else painted.

    Args:
        line: The line, its codes included.

    Returns:
        Its row.

    """
    return Row(line, max(
        cell_len(part) for part in CODES.sub('', line).split('\r')
    ))


def changes(
        former: Sequence[Row],
        rows: Sequence[Row],
        size: os.terminal_size,
        *,
        footer: bool = False,
) -> str:
    """
    Write the rows that changed, their number being the same.

    Args:
        former: What the terminal shows.
        rows: What it has to show.
        size: The one of the terminal.
        footer: Whether they are those of the footer.

    Returns:
        The codes, empty when nothing changed.

    """
    code = ''
    place = 0
    for index, (old, row) in enumerate(zip(former, rows, strict=True)):
        if old == row:
            continue
        if footer:
            line = size.lines - len(rows) + index + 1
            code += f'\x1b[{ line };1H'
        else:
            code += '\r' if code else RESTORE
            code += move(index - place)
            place = index
        code += row.over(size.columns)

    return code


class Painter:
    """
    Turns lines into what the terminal understands.

    Rich is slow for thirty frames per second: a line which is the same as
    in the last drawing is not painted again.
    """

    def __init__(self, console: Console) -> None:
        """
        Prepare the colours.

        Args:
            console: What knows those of the terminal.

        """
        # One of its own: the other one keeps what it writes until it is
        # written, and its lock too, which a frame drawn meanwhile would
        # take along with the text
        self.console = Console(
            file=io.StringIO(),
            force_terminal=True,
            color_system=cast('Any', console.color_system),
            no_color=console.no_color,
            highlighter=None,
        )
        self.known: dict[Any, Row] = {}

    def paint(self, contents: Iterable[Content]) -> list[Row]:
        """
        Paint a drawing.

        Args:
            contents: Its lines.

        Returns:
            Its rows.

        """
        known: dict[Any, Row] = {}
        rows = []
        for content in contents:
            text = Text(content) if isinstance(content, str) else content
            for line in text.split('\n', allow_blank=True) or [text]:
                key = (line.plain, line.style, tuple(line.spans))
                row = self.known.get(key) or known.get(key)
                if row is None:
                    with self.console.capture() as capture:
                        self.console.print(line, end='', soft_wrap=True)
                    row = Row(capture.get(), line.cell_len)
                known[key] = row
                rows.append(row)
        self.known = known

        return rows


class Region(io.TextIOBase):  # ruff: ignore[too-many-public-methods]
    """
    The terminal, while a session holds it.

    From top to bottom: the history, which the terminal scrolls by itself;
    the line not ended yet, if there is one; the living block, written over
    in place; the footer, on rows left out of the scrolling.

    It stands for ``sys.stdout`` and ``sys.stderr``: whatever is written by
    Rich or by a stray ``print`` ends above the footer.

    Between two frames, the cursor rests at the end of the footer, and the
    start of what lives is the saved one. A terminal changing its size
    folds and moves its rows before telling it, and forgets the saved
    cursor: only the one at the end of the content is moved with it. From
    there, what lives is as many rows up as it takes once folded.
    """

    encoding = 'utf-8'

    def __init__(
            self,
            out: TextIO,
            console: Console,
            footer: Drawing,
            listened: Callable[[], bool],
            question: Drawing | None = None,
    ) -> None:
        """
        Prepare, the terminal being untouched yet.

        Args:
            out: The terminal.
            console: What knows its colours.
            footer: What draws the keys and the status bar.
            listened: Tells whether someone reads the answers of the
                terminal, which would be typed in the shell otherwise.
            question: What draws the lines worth keeping when the footer
                leaves, the terminal having become too low.

        """
        super().__init__()
        self.out = out
        self.lock = threading.RLock()
        self.footer = footer
        self.question = question
        self.draw: Drawing | None = None
        self.painter = Painter(console)
        self.footer_painter = Painter(console)
        self.size = UNKNOWN_SIZE
        self.held = False
        # What the terminal shows, above the footer and in it
        self.rows: list[Row] = []
        self.bottom: list[Row] = []
        # Rows from the start of what lives to the footer. The place of the
        # cursor at the opening is unknown: there may be more, never less.
        self.free = 1
        # Whether that number is sure, the terminal having told the place of
        # the cursor to whoever listens to the keys
        self.located = False
        self.listened = listened
        # Counts the moves of the start: an answer is only good for the one
        # it was asked at
        self.moves = 0
        self.asked: int | None = None
        # Lines of the block already in the history, being too many
        self.frozen = 0
        # Line not ended yet
        self.tail = ''
        self.drawing = False
        # Rows the living block can take, the first ones of a higher one
        # joining the history at once: right inside a drawing too
        self.room = 0
        # The time running in it, as it is written
        self.clock = ''

    @override
    def writable(self) -> bool:
        """
        Tell that it is written to.

        Returns:
            Always.

        """
        return True

    @override
    def isatty(self) -> bool:
        """
        Tell what is behind.

        Returns:
            Whether it is a terminal.

        """
        return self.out.isatty()

    @override
    def fileno(self) -> int:
        """
        Tell what is behind.

        Returns:
            The descriptor of the terminal.

        """
        return self.out.fileno()

    @override
    def write(self, text: str) -> int:
        """
        Write above what lives.

        Args:
            text: What is written, shown at once even without an end of
                line.

        Returns:
            Its length.

        """
        # Rich writes nothing at the end of a capture, the one of a frame
        # included
        if not text:
            return 0

        with self.lock:
            if self.held:
                *lines, tail = (self.tail + tidy(text)).split('\n')
                self.update(
                    [written(line.rstrip('\r')) for line in lines],
                    tail=last_text(tail),
                )
            else:
                self.send(text)

        return len(text)

    def send(self, text: str) -> None:
        """
        Send to the terminal at once.

        A window closed is no reason to lose a solve: what is written to it
        goes nowhere, what waits to be written included: the process would
        end on it.

        Args:
            text: The text and its codes.

        """
        with self.lock:
            try:
                self.out.write(text)
                self.out.flush()
            except OSError as error:
                logger.info('The terminal is gone: %s', error)
                discard(self.out)

    def measure(self) -> os.terminal_size:
        """
        Look at the terminal: it changes before saying so.

        Returns:
            Its size.

        """
        try:
            size = os.get_terminal_size(self.out.fileno())
        except OSError:
            return self.size

        return size if size.columns and size.lines else UNKNOWN_SIZE

    def take(self) -> None:
        """Take the bottom of the terminal, the cursor staying in place."""
        with self.lock:
            if self.held:
                return
            self.held = True
            self.size = self.measure()
            self.rows, self.bottom = [], []
            self.free = 1
            self.located = False
            self.asked = None
            self.frozen = 0
            self.send(f'{ CURSOR_OFF }\r{ SAVE }')
            self.update(footer=True)

    def release(self, *, settled: bool = True) -> None:
        """
        Give the terminal back, the footer gone.

        It can be done again without any effect. It is not named ``close``:
        Python calls that one by itself when a file is collected.

        Args:
            settled: Whether what lives stays there, or leaves with the
                footer.

        """
        with self.lock:
            if not self.held:
                return
            self.held = False
            rows = [row.code for row in self.rows]
            if self.tail and self.tail not in rows:
                rows.append(self.tail)
            lines = ''.join(f'{ row }\r\n' for row in rows)
            size = self.measure()
            start = self.start(size, moved=size != self.size)
            self.send(
                f'{ FRAME }{ start }{ ERASE_BELOW }'
                f'{ lines if settled else "" }{ CURSOR }{ FRAME_END }',
            )
            if settled:
                self.tail = ''

    def ask(self) -> None:
        """Ask the terminal where what lives starts, if it is not known."""
        if self.listened() and not self.located and self.asked is None:
            self.asked = self.moves
            self.send(f'{ RESTORE }{ WHERE }{ self.rest() }')

    def locate(self, row: int) -> None:
        """
        Learn where what lives starts.

        Args:
            row: The one of the terminal, counted from 1.

        """
        with self.lock:
            asked, self.asked = self.asked, None
            if not self.held or asked is None:
                return
            if asked == self.moves and self.measure() == self.size:
                top = self.size.lines - len(self.bottom)
                self.free = max(self.free, top - row + 1)
                self.located = True
            else:
                self.ask()

    def live(self, draw: Drawing | None, clock: str = '') -> None:
        """
        Draw the living block, in place of the former one.

        Args:
            draw: What draws it, None to erase it.
            clock: The time running in it, if there is one.

        """
        with self.lock:
            self.draw = draw
            self.clock = clock
            self.update()

    def tick(self, clock: str) -> None:
        """
        Write the running time over the former one, drawing nothing else.

        Its row is known already: neither the block nor Rich is asked
        anything, thirty times a second. The block is drawn again when the
        row cannot be told, or is not the same any more.

        Args:
            clock: The time, which the block has to draw from now on.

        """
        with self.lock:
            former, self.clock = self.clock, clock
            index = next((
                index for index in reversed(range(len(self.rows)))
                if former and former in self.rows[index].code
            ), None)
            if (
                    index is None or not self.held
                    or len(former) != len(clock)
                    or self.measure() != self.size
            ):
                self.update()
                return

            code, width = self.rows[index]
            before, _, after = code.rpartition(former)
            row = Row(f'{ before }{ clock }{ after }', width)
            self.rows[index] = row
            self.send(
                f'{ FRAME }{ WRAP_OFF }{ RESTORE }{ move(index) }{ row.code }'
                f'{ self.rest() }{ WRAP }{ FRAME_END }',
            )

    def compose(self, size: os.terminal_size, footer: int) -> list[Row]:
        """
        Draw what lives.

        Args:
            size: The one of the terminal.
            footer: Rows of the footer.

        Returns:
            Its rows, those not holding in the terminal included.

        """
        self.room = size.lines - footer
        if size.columns != self.size.columns:
            # The lines are not the same ones: rather twice than lost
            self.frozen = 0
        block = self.painter.paint(
            self.draw(current_theme(), size.columns) if self.draw else (),
        )
        if self.frozen >= len(block):
            self.frozen = 0
        block = block[self.frozen:]
        over = max(0, len(block) - self.room)
        self.frozen += over
        # Out of room, the line waits for its end rather than for a line of
        # the block to leave
        tail = (
            [written(self.tail)] if self.tail and len(block) < self.room else []
        )

        return [*block[:over], *tail, *block[over:]]

    def update(
            self,
            lines: Iterable[Row] = (),
            *,
            settled: bool = False,
            tail: str | None = None,
            footer: bool = False,
            moved: bool = False,
    ) -> None:
        """
        Draw a frame, sending only what changed.

        The drawings are called there: one writing to the terminal would
        ask for itself again.

        Args:
            lines: Lines for the history.
            settled: Whether what lives joins it too.
            tail: The line not ended yet, None when it did not change.
            footer: Whether the footer has changed.
            moved: Whether the terminal said it changed: it may be back to
                its former size, having forgotten the region.

        Raises:
            RuntimeError: A drawing writes to the terminal.

        """
        with self.lock:
            if self.drawing:
                msg = 'a drawing returns its lines, and writes nothing'
                raise RuntimeError(msg)
            if not self.held:
                return
            if tail is not None:
                self.tail = tail
            size = self.measure()
            moved = moved or size != self.size
            self.drawing = True
            try:
                bottom = (
                    self.compose_footer(size) if moved or footer
                    else self.bottom
                )
                live = self.compose(size, len(bottom))
                above = [*lines]
                if self.question and self.bottom and not bottom:
                    above.extend(self.footer_painter.paint(
                        self.question(current_theme(), size.columns),
                    ))
            finally:
                self.drawing = False
            if settled:
                above.extend(live)
                if self.tail and self.tail not in {row.code for row in live}:
                    above.append(written(self.tail))
                live = []
                self.draw, self.tail, self.frozen = None, '', 0
                self.clock = ''
            over = max(0, len(live) - (size.lines - len(bottom)))
            above.extend(live[:over])
            # What is too wide is cut by the terminal, and not folded
            live = [
                Row(row.code, min(row.width, size.columns))
                for row in live[over:]
            ]

            if moved or len(bottom) != len(self.bottom):
                code = self.redraw(
                    above, live, bottom, size, moved=moved,
                )
            else:
                code = changes(self.bottom, bottom, size, footer=True)
                if above or len(live) != len(self.rows):
                    code += self.scroll(above, live)
                else:
                    code += changes(self.rows, live, size)
            self.size, self.rows, self.bottom = size, live, bottom
            if code:
                # Between two frames, a terminal not folding what it is
                # written would cut the rows it holds when it gets narrower
                self.send(
                    f'{ FRAME }{ WRAP_OFF }{ code }{ self.rest() }{ WRAP }'
                    f'{ FRAME_END }',
                )
            self.ask()

    def compose_footer(self, size: os.terminal_size) -> list[Row]:
        """
        Draw the footer.

        Args:
            size: The one of the terminal.

        Returns:
            Its rows, none when the terminal is too low.

        """
        if size.lines < MINIMUM_ROWS:
            return []

        return self.footer_painter.paint(
            self.footer(current_theme(), size.columns),
        )[SESSION_ROWS - size.lines:]

    def scroll(self, above: Sequence[Row], live: Sequence[Row]) -> str:
        """
        Write lines for the history, then what lives under them.

        Args:
            above: The lines.
            live: The rows of what lives.

        Returns:
            The codes, the start of what lives being saved.

        """
        columns = self.size.columns
        lines = ''.join(f'{ row.over(columns) }\r\n' for row in above)
        used = sum(row.height(columns) for row in above)
        rows = '\r\n'.join(row.over(columns) for row in live)
        # Left by what lived there, and was higher
        blank = max(0, len(self.rows) - used - len(live))
        erased = '\r\n'.join([ERASE_LINE] * blank)
        between = '\r\n' if live and blank else ''
        back = move(-max(0, len(live) + blank - 1))
        self.free = max(self.free - used, len(live), 1)
        self.moves += 1

        return (
            f'{ RESTORE }{ WRAP if lines else "" }{ lines }{ WRAP_OFF }'
            f'{ rows }{ between }{ erased }\r{ back }{ SAVE }'
        )

    def rest(self) -> str:
        """
        Send the cursor where a terminal changing its size moves it well.

        Returns:
            The code: at the end of the footer, of what lives without one.

        """
        columns, lines = self.size
        if self.bottom:
            return f'\x1b[{ lines };{ columns }H'
        if self.rows:
            down = move(len(self.rows) - 1)
            return f'{ RESTORE }{ down }\x1b[{ columns }G'

        return RESTORE

    def start(self, size: os.terminal_size, *, moved: bool) -> str:
        """
        Go from the rest to the start of what lives.

        Args:
            size: The one of the terminal.
            moved: Whether it just changed.

        Returns:
            The codes, the whole terminal scrolling again.

        """
        if not moved:
            return f'{ RESTORE }{ WHOLE_REGION }'

        up = self.climb(size)
        # Pushed in the history by its own folds, a line of what lived there
        # would go on with the first one written: that row is left blank
        blank = f'{ ERASE_BELOW }\r\n' if up >= size.lines else ''

        return f'{ WHOLE_REGION }\r{ move(-up) }{ blank }'

    def climb(self, size: os.terminal_size) -> int:
        """
        Measure what is above the rest, folded by a terminal just changed.

        Args:
            size: The one of the terminal.

        Returns:
            Rows up to the start of what lives.

        """
        up = sum(
            row.height(size.columns) for row in (*self.rows, *self.bottom)
        ) - 1
        if self.bottom:
            up += self.free - len(self.rows)

        return max(0, up)

    def redraw(
            self,
            above: Sequence[Row],
            live: list[Row],
            bottom: list[Row],
            size: os.terminal_size,
            *,
            moved: bool,
    ) -> str:
        """
        Draw everything again: the footer or the terminal changed its size.

        Args:
            above: Lines for the history.
            live: The rows of what lives.
            bottom: Those of the footer.
            size: The one of the terminal.
            moved: Whether it is the terminal.

        Returns:
            The codes, the start of what lives being saved.

        """
        columns = size.columns
        self.moves += 1
        start = self.start(size, moved=moved)
        lines = ''.join(f'{ row.code }\r\n' for row in above)
        used = sum(row.height(columns) for row in above)
        height = max(1, len(live))
        top = size.lines - len(bottom)
        # Lines are pushed up first where the footer comes over them
        rows = height + len(bottom) - 1
        room = '\r\n' * rows
        # A smaller terminal ends with the end of the footer, a larger one
        # maybe under it: only then is the start not known any more
        grown = moved and (
            columns > self.size.columns or size.lines > self.size.lines
        )
        if grown and bottom:
            # Next to the footer, where it will be found again whatever the
            # terminal does of the rows it gained
            place = f'\x1b[{ top - height + 1 };1H'
            self.free = height
        else:
            before = self.free + len(self.bottom)
            if moved:
                before = 1 + self.climb(size)
                if before > size.lines:
                    # The first row was left blank
                    before = size.lines - 1
            self.free = max(before - len(bottom) - used, height)
            down = 0
            if moved:
                # The next change may fold these too: from the first row,
                # what lives would be pushed in the history
                margin = MARGIN + sum(
                    row.width >= columns for row in (*live, *bottom)
                )
                down = max(0, min(
                    margin - (top - self.free), self.free - height,
                ))
                self.free -= down
            place = f'\r{ move(down - rows) }'
        footer = ''.join(
            f'\x1b[{ top + index };1H{ row.code }'
            for index, row in enumerate(bottom, 1)
        )
        region = f'\x1b[1;{ top }r' if bottom else ''

        return (
            f'{ start }{ ERASE_BELOW }{ WRAP }{ lines }{ WRAP_OFF }{ room }'
            f'{ place }{ SAVE }{ region }{ footer }{ RESTORE }'
            + '\r\n'.join(row.code for row in live)
        )


class Screen:  # ruff: ignore[too-many-public-methods]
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
        # The terminal during a session, and the block living outside one
        self.region: Region | None = None
        # Whether the keys are read, the answers of the terminal among them
        self.listened = False
        self.block: Drawing | None = None
        self.hidden = False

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
        if self.region:
            return self.region.measure().columns

        return self.console.width

    @property
    def pinned(self) -> bool:
        """
        Whether the keys and the status bar are seen.

        They are not in a file, nor in a terminal too low: an alert has to
        be written among the lines.
        """
        return bool(self.region and self.region.bottom)

    @contextmanager
    def session(
            self, footer: Drawing, question: Drawing | None = None,
    ) -> Generator[None]:
        """
        Keep the keys and the status bar at the bottom for a while.

        The terminal is given back whatever happens, provided that a signal
        ends the session by an exception. Nothing is pinned when nobody is
        watching.

        Args:
            footer: What draws the keys and the status bar, called again at
                each ``refresh`` and when the terminal changes its size.
            question: What draws the lines to write once in the history when
                the terminal becomes too low for the footer.

        Yields:
            None, for the duration of the session.

        """
        if (
                self.region or not watched(sys.stdout)
                or self.console.is_dumb_terminal
        ):
            yield
            return

        with self.lock:
            self.erase()
        region = Region(
            sys.stdout, self.console, footer, lambda: self.listened, question,
        )
        errors = (
            redirect_stderr(region) if watched(sys.stderr) else nullcontext()
        )
        with redirect_stdout(region), errors, resized(
                partial(region.update, footer=True, moved=True),
        ):
            self.region = region
            try:
                region.take()
                yield
            finally:
                region.release()
                self.region = None
                self.hidden = False

    def refresh(self) -> None:
        """Draw the keys and the status bar again: they changed."""
        if self.region:
            self.region.update(footer=True)

    def live(self, draw: Drawing | None, clock: str = '') -> None:
        """
        Draw a block written over in place, until it is settled.

        Outside a session, only what it ends up being is written, but in a
        dumb terminal: its last line is written over there. Neither the
        block nor the footer may write to the terminal while they are drawn.

        Args:
            draw: What draws it, called again when the terminal changes its
                size; None to erase the block.
            clock: The time running in it, as it is drawn, for ``tick``. It
                is on one of its last lines, and nowhere under.

        """
        if self.region:
            self.region.live(draw, clock)
        else:
            self.block = draw
            if draw and self.console.is_dumb_terminal and watched(sys.stdout):
                self.write(over_line(draw, self.width - 1, clock), flush=True)

    def tick(self, clock: str) -> None:
        """
        Move the running time of the living block on, and nothing else.

        This is for thirty frames a second: what draws the block is not
        called, but has to give that time if it is.

        Args:
            clock: The time, in place of the one given to ``live``.

        """
        if self.region:
            self.region.tick(clock)
        else:
            self.live(self.block, clock)

    def settle(
            self, plain: Callable[[], Iterable[Content]] | None = None,
    ) -> None:
        """
        Let the living block join the history, as it is now.

        Args:
            plain: The same data as plain text, for a redirected output;
                the block itself by default.

        """
        if self.region:
            self.region.update(settled=True)
        elif self.block:
            draw, self.block = self.block, None
            self.present(draw, plain or partial(
                draw, current_theme(), self.width,
            ))

    @contextmanager
    def released(self) -> Generator[None]:
        """
        Give the terminal back for a while, to a shell for instance.

        Yields:
            None, for as long as it is someone else's.

        """
        if self.region:
            self.region.release(settled=False)
        elif self.hidden:
            self.command(CURSOR)
        try:
            yield
        finally:
            if self.region:
                self.region.take()
            elif self.hidden:
                self.command(CURSOR_OFF)

    def show(
            self,
            lines: Iterable[Content],
            *,
            aside: bool = False,
            end: str = '\n',
    ) -> None:
        """
        Write lines, the terminal folding none of them.

        Args:
            lines: Lines of the bricks, or of the plain text.
            aside: Whether they go to the error output.
            end: What follows the last one.

        """
        console = self.notices if aside else self.console
        texts = [
            Text(line) if isinstance(line, str) else line for line in lines
        ]
        with self.lock:
            self.erase()
            if texts:
                console.print(
                    Text('\n').join(texts), soft_wrap=True, end=end,
                )

    def present(
            self,
            draw: Callable[[TerminalTheme, int], Iterable[Content]],
            plain: Callable[[], Iterable[Content]],
            *,
            aside: bool = False,
            end: str = '\n',
    ) -> None:
        """
        Show a screen, or the same data as plain text when redirected.

        Args:
            draw: The screen, for a theme and a width.
            plain: The plain text, which has no width.
            aside: Whether it goes to the error output, as what is told
                besides the answer and would spoil a file.
            end: What follows the last line.

        """
        drawing = self.notices.is_terminal if aside else self.drawing
        width = self.notices.width if aside else self.width
        self.show(
            draw(current_theme(), width) if drawing else plain(),
            aside=aside, end=end,
        )

    def ask(
            self,
            draw: Callable[[TerminalTheme, int], Iterable[Content]],
            plain: Callable[[], Iterable[Content]],
    ) -> str:
        """
        Ask a question, and wait for the line typed after it.

        On the error output when the other one is redirected: it would be
        waited for without having been read.

        Args:
            draw: The question, for a theme and a width.
            plain: The question as plain text.

        Returns:
            The answer.

        """
        aside = not self.drawing
        self.present(
            lambda theme, width: with_room(draw(theme, width)),
            lambda: with_room(plain()),
            aside=aside, end='',
        )

        return input()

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
        if self.region:
            self.region.send(code)
        elif watched(sys.stdout):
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
        Show or hide the cursor, which is always hidden during a session.

        Args:
            visible: Whether it is seen.

        """
        if not self.region:
            self.hidden = not visible
            self.command(CURSOR if visible else CURSOR_OFF)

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
        if self.region:
            self.region.send('\a')
            return
        with self.lock:
            for stream in (sys.stdout, sys.stderr):
                if watched(stream):
                    stream.write('\a')
                    stream.flush()
                    return


def with_room(lines: Iterable[Content]) -> list[Content]:
    """
    Leave a space after a question, for what is typed.

    Args:
        lines: The lines of the question.

    Returns:
        The same lines, the last one being ready for the answer.

    """
    *above, last = lines

    return [*above, Text.assemble(last, ' ')]


def over_line(draw: Drawing, width: int, clock: str = '') -> str:
    """
    Give the last line of a block, to be written over the current one.

    It is the one of the running time when there is one.

    Args:
        draw: What draws it.
        width: Columns to blank, one less than the terminal has: some fold
            at the last one.
        clock: The running time.

    Returns:
        The line without its colours, what is written next taking its place.

    """
    lines = [*draw(current_theme(), width)] or ['']
    line = cut(next(
        (line for line in reversed(lines) if clock in str(line)), lines[-1],
    ), width).plain

    return f'\r{ line }{ " " * (width - cell_len(line)) }\r'


@contextmanager
def resized(refresh: Callable[[], None]) -> Generator[None]:
    """
    Listen to the terminal changing its size, where it tells so.

    Every frame looks at it anyway: this is for a screen at rest.

    Args:
        refresh: What to do then.

    Yields:
        None, for as long as it is listened to.

    """
    number = getattr(signal, 'SIGWINCH', None)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        number = None
    if number is None:
        yield
        return

    loop.add_signal_handler(number, refresh)
    try:
        yield
    finally:
        loop.remove_signal_handler(number)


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
    # Linux tells an error whatever is asked, macOS a hang-up, and only to
    # whoever asks for something
    poller.register(output, select.POLLOUT)
    gone = select.POLLERR | select.POLLHUP

    return any(event & gone for _, event in poller.poll(0))


def discard(stream: TextIO) -> None:
    """
    Send what is written to a stream nowhere, its other end being closed.

    Python writes what is left when it exits: it has to go somewhere.

    Args:
        stream: The stream.

    """
    nowhere = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere, stream.fileno())
    os.close(nowhere)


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

    discard(sys.stdout)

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
