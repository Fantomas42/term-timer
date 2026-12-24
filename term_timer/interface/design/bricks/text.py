"""
Text of the bricks: colour it, cut it, fold it, align it.

A plain string is written as it is, brackets included: only ``markup``
reads tags. Every width is a number of cells, as the terminal counts them.
"""
import re
from collections.abc import Iterable
from collections.abc import Iterator
from typing import Final

from rich.cells import cell_len
from rich.style import Style
from rich.text import Span
from rich.text import Text

from term_timer.interface.design.theme import TerminalTheme
from term_timer.triggers import DEFAULT_TRIGGERS

type Content = str | Text

# Width of a screen under which frames lose their sides and keys their gesture
STANDARD_WIDTH: Final = 80

# Width of a screen past which a compact one has nothing more to show
COMPACT_WIDTH: Final = 100

ELLIPSIS: Final = '…'

# A space where a line is never folded, unless it is wider than the screen.
# It never leaves the bricks: an algorithm is copied with ordinary spaces.
HARD_SPACE: Final = '\u00a0'

# Tags of the reconstruction, underlined and never folded
UNDERLINED: Final = frozenset({*DEFAULT_TRIGGERS, 'pre-auf', 'post-auf'})

# Characters without a width of their own, which would break a frame
CONTROLS: Final = re.compile(r'[\x00-\x09\x0b-\x1f\x7f-\x9f]')

# Where a line may be folded, the best places first
BREAKS: Final = (
    re.compile(r'[^ ]+'),
    re.compile(rf'[^{ HARD_SPACE }]+'),
    re.compile(r'[^-]*-+|[^-]+'),
)


def named_style(theme: TerminalTheme, name: str) -> Style:
    """
    Resolve a name, attributes before it: ``dim``, ``bold text``.

    Args:
        theme: The theme to take the colour from.
        name: A name of the theme, after any number of attributes.

    Returns:
        The style.

    """
    *attributes, key = name.split()
    if not attributes:
        return theme.style(key)

    return theme.style(key) + Style.parse(' '.join(attributes))


def paint(theme: TerminalTheme, *parts: Content | tuple[str, str]) -> Text:
    """
    Write parts one after the other.

    Args:
        theme: The theme to take the colours from.
        parts: A string written as it is, a string and the name of its
            style, or a text already coloured.

    Returns:
        The text.

    """
    return Text.assemble(*(
        (part[0], named_style(theme, part[1]))
        if isinstance(part, tuple) else part
        for part in parts
    ))


def linked(
        theme: TerminalTheme, text: str, url: str, name: str = 'link',
) -> Text:
    """
    Write a text leading to a page, in a terminal knowing about links.

    Args:
        theme: The theme to take the colour from.
        text: What is read.
        url: The page, percent-encoded.
        name: Name of the style of the text.

    Returns:
        The text.

    """
    return Text(text, named_style(theme, name) + Style(link=url))


def markup(theme: TerminalTheme, source: str) -> Text:
    """
    Read a text with tags, whose names are those of the theme.

    A trigger is underlined, and is not folded in its middle.

    Args:
        theme: The theme to take the colours from.
        source: The text, any part coming from the user being escaped.

    Returns:
        The coloured text.

    """
    text = Text.from_markup(source, emoji=False)
    spans = []
    plain = text.plain
    for start, end, name in text.spans:
        style = named_style(theme, str(name))
        if name in UNDERLINED:
            style += Style(underline=True)
            plain = plain[:start] + hold(plain[start:end]) + plain[end:]
        spans.append(Span(start, end, style))

    return Text(plain, spans=spans)


def hold(text: str) -> str:
    """
    Keep words together when a line is folded.

    Args:
        text: A short value and its label, a group of moves.

    Returns:
        The same text, only folded when it is wider than the screen.

    """
    return text.replace(' ', HARD_SPACE)


def as_text(content: Content) -> Text:
    """
    Prepare a content to be laid out, without changing it.

    Returns:
        A text of its own, without control characters but line feeds.

    """
    text = Text(content) if isinstance(content, str) else content.copy()
    text.plain = CONTROLS.sub(' ', text.plain)

    return text


def release(line: Text) -> Text:
    """
    Finish a line laid out: ordinary spaces, and one span a colour.

    A line put together word by word would send its colour with each word.

    Returns:
        The same line.

    """
    line.plain = line.plain.replace(HARD_SPACE, ' ')
    if len(line.spans) < 2:
        return line

    spans: list[Span] = []
    ends: dict[tuple[int, str | Style], int] = {}
    for start, end, style in line.spans:
        index = ends.pop((start, style), None)
        if index is None:
            index = len(spans)
            spans.append(Span(start, end, style))
        else:
            spans[index] = Span(spans[index].start, end, style)
        ends[end, style] = index
    line.spans = spans

    return line


def cut(content: Content, width: int) -> Text:
    """
    Shorten a text to one line, for what is written in full elsewhere.

    Args:
        content: The text.
        width: Columns available.

    Returns:
        The text, ended by an ellipsis when it did not fit.

    """
    line = as_text(content)
    line.plain = line.plain.replace('\n', ' ')
    if line.cell_len <= width:
        return release(line)

    start, end = next(
        chop(line.plain, 0, len(line), width - cell_len(ELLIPSIS)),
    )
    kept = line[start:end]
    kept.rstrip()

    return release(Text.assemble(kept, ELLIPSIS))


def chop(
        plain: str,
        start: int,
        end: int,
        width: int,
) -> Iterator[tuple[int, int]]:
    """
    Split a text anywhere, for want of a better place.

    Yields:
        Where each piece starts and ends, none wider than asked.

    """
    for index in range(start + 1, end):
        if cell_len(plain[start:index + 1]) > width:
            yield start, index
            start = index
    yield start, end


def words(
        plain: str,
        start: int,
        end: int,
        width: int,
        breaks: tuple[re.Pattern[str], ...] = BREAKS,
) -> Iterator[tuple[int, int]]:
    """
    Split a line into what can be moved to the next one.

    A word wider than the screen is split where words are held together,
    then after a hyphen, and anywhere in the end.

    Args:
        plain: The text.
        start: Where the line starts.
        end: Where the line ends.
        width: Columns a word can take.
        breaks: Where to split, the best places first.

    Yields:
        Where each word starts and ends, the gap before it left out.

    """
    if not breaks:
        yield from chop(plain, start, end, width)
        return

    for match in breaks[0].finditer(plain, start, end):
        if cell_len(match[0]) <= width:
            yield match.span()
        else:
            yield from words(
                plain, *match.span(), width, breaks[1:],
            )


def wrap(content: Content, width: int, hang: int = 0) -> list[Text]:
    """
    Fold a text at its spaces, a word too long after its hyphens.

    Args:
        content: The text, its line feeds being followed.
        width: Columns available.
        hang: Columns left empty at the start of the lines that follow.

    Returns:
        The lines, at least one, none wider than asked.

    """
    text = as_text(content)
    if text.cell_len <= width and '\n' not in text.plain:
        return [release(text)]

    # A comment often ends with a line feed: it is not one more line
    text.rstrip()
    plain = text.plain
    # Folded by its places in the string: a text is slow to cut and to join
    places: list[tuple[int, int]] = []
    start = 0
    for part in plain.split('\n'):
        first = last = start
        for word, end in words(
                plain, start, start + len(part), width - hang,
        ):
            room = width - hang if places else width
            if cell_len(plain[first:end]) > room:
                if last > first:
                    places.append((first, last))
                first = word
            last = end
        places.append((first, last))
        start += len(part) + 1

    blank = ' ' * hang

    return [
        release(Text.assemble(blank if index else '', text[start:end]))
        for index, (start, end) in enumerate(places)
    ]


def align(line: Text, width: int, *, right: bool = False) -> Text:
    """
    Fill a line up to a width, without colouring what is added.

    Args:
        line: The line, returned as it is when it is wide enough.
        width: Columns to fill.
        right: Whether the text goes to the right.

    Returns:
        The line.

    """
    blank = ' ' * (width - line.cell_len)

    return Text.assemble(blank, line) if right else Text.assemble(line, blank)


def flow(
        items: Iterable[Content],
        width: int,
        gap: int = 3,
        hang: int = 0,
) -> list[Text]:
    """
    Lay items out one after the other, none being split if it can fit.

    Args:
        items: The items.
        width: Columns available.
        gap: Columns between two items.
        hang: Columns left empty at the start of the lines that follow.

    Returns:
        The lines, none wider than asked.

    """
    lines: list[Text] = []
    for item in items:
        pieces = wrap(item, width - hang)
        if (
                lines and len(pieces) == 1
                and lines[-1].cell_len + gap + pieces[0].cell_len <= width
        ):
            lines[-1] = Text.assemble(lines[-1], ' ' * gap, pieces[0])
            continue
        for piece in pieces:
            blank = ' ' * hang if lines else ''
            lines.append(Text.assemble(blank, piece))

    return lines


def spread(
        left: Content,
        right: Content,
        width: int,
        hang: int = 0,
) -> list[Text]:
    """
    Write a text, and another one at the end of its first line.

    Args:
        left: The text, folded next to the other one.
        right: The text pushed to the right, on its own line when it would
            take more than half of the room.
        width: Columns available.
        hang: Columns left empty at the start of the lines that follow.

    Returns:
        The lines, none wider than asked.

    """
    end = as_text(right)
    room = width - end.cell_len - 2
    if not end or '\n' in end.plain or room < width // 2:
        return [*wrap(left, width, hang), *(wrap(end, width) if end else ())]

    first, *others = wrap(left, room, hang)

    return [Text.assemble(align(first, room + 2), release(end)), *others]
