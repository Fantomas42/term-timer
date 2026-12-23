"""Curve: values in braille with their scale, what both graphs stand on."""
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import flow
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme

BRAILLE: Final = 0x2800

# Dots of a character: two columns of four, from the bottom to the top
DOTS: Final = ((0x40, 0x04, 0x02, 0x01), (0x80, 0x20, 0x10, 0x08))
DOTS_WIDE: Final = len(DOTS)
DOTS_HIGH: Final = len(DOTS[0])

# Character of each set of dots, the rule of the mean when there is none
GLYPHS: Final = ('─', *(chr(BRAILLE + mask) for mask in range(1, 0x100)))

# Columns the numbers on the left take at least, and the axis after them
NUMBERS: Final = 4
AXIS: Final = 2

type Values = Sequence[float | None]


class Series(NamedTuple):
    """Values drawn in the same colour, None being a gap in their line."""

    name: str
    colour: str
    values: Values
    # What the legend tells after the name
    note: str = ''
    # Draw the extent of the values sharing a column, not their mean
    extent: bool = False


class Curve(NamedTuple):
    """Lines of a curve, and where its axis goes."""

    lines: list[Text]
    # Columns on the left of the axis, and those of the curve
    margin: int
    room: int


def column_of(index: int, count: int, dots: int) -> int:
    """
    Find where a value is drawn, both ends being used.

    Returns:
        A column of dots, the middle one for a value alone.

    """
    if count == 1:
        return dots // 2

    return round(index * (dots - 1) / (count - 1))


def extents(
        values: Values,
        dots: int,
        *,
        extent: bool,
) -> list[tuple[float, float] | None]:
    """
    Spread values over the columns of dots.

    Args:
        values: The values.
        dots: Number of columns.
        extent: Whether values sharing a column give their extent, or
            their mean.

    Returns:
        The lowest and highest value of each column, None for a gap.

    """
    count = len(values)
    spans: list[tuple[float, float] | None] = [None] * dots

    if count > dots:
        for column in range(dots):
            part = [
                value for value in values[
                    column * count // dots:(column + 1) * count // dots
                ]
                if value is not None
            ]
            if part and extent:
                spans[column] = min(part), max(part)
            elif part:
                mean = sum(part) / len(part)
                spans[column] = mean, mean
        return spans

    # A value alone is a level line
    if count == 1:
        values = (values[0], values[0])
        count = 2

    for index, value in enumerate(values):
        if value is None:
            continue
        start = column_of(index, count, dots)
        spans[start] = value, value
        following = values[index + 1] if index + 1 < count else None
        if following is None:
            continue
        end = column_of(index + 1, count, dots)
        for column in range(start + 1, end):
            between = value + (following - value) * (
                (column - start) / (end - start)
            )
            spans[column] = between, between

    return spans


@dataclass(frozen=True)
class Scale:
    """The levels values are drawn at, from the bottom to the top."""

    low: float
    high: float
    rows: int
    invert: bool

    def level(self, value: float) -> int:
        """
        Find the dot a value is drawn at, equal values being in the middle.

        Returns:
            The rank of the dot, from the bottom.

        """
        levels = self.rows * DOTS_HIGH
        if self.high == self.low:
            return levels // 2

        share = (value - self.low) / (self.high - self.low)
        share = max(0., min(1., share))

        return round((1 - share if self.invert else share) * (levels - 1))

    def row(self, level: int) -> int:
        """
        Find the line of a dot.

        Returns:
            The rank of the line, from the top.

        """
        return self.rows - 1 - level // DOTS_HIGH

    def marks(self, digits: int) -> dict[int, str]:
        """
        Choose the numbers written on the left, each one a single time.

        Args:
            digits: Decimals of the numbers.

        Returns:
            The number of each line that has one.

        """
        if self.high == self.low:
            return {self.row(self.level(self.low)): f'{ self.low:.{digits}f}'}

        last = self.rows - 1
        marks: dict[int, str] = {}
        for row in sorted({0, round(last / 3), round(last * 2 / 3), last}):
            share = (row if self.invert else last - row) / max(1, last)
            text = f'{ self.low + (self.high - self.low) * share:.{digits}f}'
            if text not in marks.values():
                marks[row] = text

        return marks


def trace(
        series: Sequence[Series],
        scale: Scale,
        room: int,
) -> tuple[list[list[int]], list[list[str]]]:
    """
    Draw values, dot by dot.

    Args:
        series: The values, the last ones giving their colour to a
            character several series go through.
        scale: The levels they are drawn at.
        room: Columns of the curve.

    Returns:
        The dots and the colour of each character, by line then column, a
        character without a colour being empty.

    """
    masks = [[0] * room for _ in range(scale.rows)]
    colours = [[''] * room for _ in range(scale.rows)]
    for one in series:
        former: tuple[int, int] | None = None
        spans = extents(one.values, room * DOTS_WIDE, extent=one.extent)
        for column, span in enumerate(spans):
            if span is None:
                former = None
                continue
            bottom = top = scale.level(span[0])
            if span[1] != span[0]:
                bottom, top = sorted((bottom, scale.level(span[1])))
            reached = bottom, top
            if former is not None:
                # Join the column before, which may be far above or below
                bottom = min(bottom, former[1] + 1)
                top = max(top, former[0] - 1)
            former = reached
            place = column // DOTS_WIDE
            dots = DOTS[column % DOTS_WIDE]
            for dot in range(bottom, top + 1):
                row = scale.row(dot)
                masks[row][place] |= dots[dot % DOTS_HIGH]
                colours[row][place] = one.colour

    return masks, colours


def curve(  # ruff: ignore[too-many-parameters]
        theme: TerminalTheme,
        series: Sequence[Series],
        width: int,
        *,
        rows: int,
        digits: int = 1,
        mean: float | None = None,
        invert: bool = False,
) -> Curve | None:
    """
    Draw values over the same scale, the last series on top.

    Args:
        theme: The theme to take the colours from.
        series: The values, all series being as long.
        width: Columns available.
        rows: Lines to fill.
        digits: Decimals of the scale.
        mean: Level of a rule drawn behind the curves, always on the scale.
        invert: Whether the lowest value is at the top.

    Returns:
        The curve, None when there is no value to draw.

    """
    known = [
        value for one in series for value in one.values if value is not None
    ]
    if not known:
        return None
    if mean is not None:
        known.append(mean)

    scale = Scale(min(known), max(known), rows, invert)
    marks = scale.marks(digits)
    margin = max(NUMBERS, *(len(text) for text in marks.values()))
    room = width - margin - AXIS
    masks, colours = trace(series, scale, room)
    if mean is not None:
        ruled = scale.row(scale.level(mean))
        colours[ruled] = [colour or 'caution' for colour in colours[ruled]]

    lines = []
    for row in range(rows):
        line = paint(
            theme,
            align(paint(theme, (marks.get(row, ''), 'dim')),
                  margin, right=True),
            (' ┤' if row in marks else ' │', 'line'),
        )
        glyphs = ''.join(map(GLYPHS.__getitem__, masks[row]))
        column = 0
        for colour, group in groupby(colours[row]):
            size = len(list(group))
            if colour:
                line.append(
                    glyphs[column:column + size], theme.style(colour),
                )
            else:
                line.append(' ' * size)
            column += size
        lines.append(line)

    return Curve(lines, margin, room)


def curve_legend(
        theme: TerminalTheme,
        series: Sequence[Series],
        width: int,
        note: str = '',
) -> list[Text]:
    """
    Name the curves.

    Args:
        theme: The theme to take the colours from.
        series: The curves.
        width: Columns available.
        note: What the notes of the curves are.

    Returns:
        The lines, none wider than asked.

    """
    items = [
        paint(
            theme, (hold(f'● { one.name }'), one.colour),
            (hold(f' { one.note }') if one.note else '', 'text'),
        )
        for one in series
    ]
    if note:
        items.append(paint(theme, (hold(note), 'dim')))

    return flow(items, width)


def mean_note(
        theme: TerminalTheme,
        drawn: Curve,
        text: str,
        name: str = 'mean',
) -> Text:
    """
    Tell what the rule behind the curves is worth.

    Args:
        theme: The theme to take the colours from.
        drawn: The curve.
        text: The level and its unit.
        name: What the level is.

    Returns:
        The line.

    """
    return paint(
        theme, ' ' * (drawn.margin + AXIS), (f'─ { name } ', 'caution'),
        (text, 'dim'),
    )
