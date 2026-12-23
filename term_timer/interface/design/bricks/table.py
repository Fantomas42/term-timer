"""Table: rows under their titles, whatever the width."""
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import zip_longest
from typing import Final

from rich.text import Text

from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.theme import TerminalTheme

GAPS: Final = (2, 1)

# A character can take two columns
NARROWEST: Final = 2


@dataclass(frozen=True)
class Column:
    """
    A column of a table.

    Attributes:
        title: Its title.
        right: Whether its values go to the right, as numbers do.
        rank: Its place among the columns leaving when room is short, the
            highest first, those of the same rank together. A column
            without a rank never leaves.
        fold: Columns its text can be folded down to, 0 to keep it whole.

    """

    title: str
    right: bool = False
    rank: int = 0
    fold: int = 0


@dataclass(frozen=True)
class Under:
    """A line of its own under a row, taking the whole width."""

    content: Content
    indent: int = 0


def total(widths: Sequence[int], gap: int) -> int:
    """
    Measure a table.

    Returns:
        Its width, with its gaps.

    """
    return sum(widths) + gap * (len(widths) - 1)


def shrink(widths: list[int], floors: Sequence[int], excess: int) -> int:
    """
    Take columns away from the widest cells, one at a time.

    Args:
        widths: Width of each column, changed in place.
        floors: Width under which each is left alone.
        excess: How much to take away.

    Returns:
        What could not be taken away.

    """
    while excess > 0:
        loose = [
            index for index, width in enumerate(widths)
            if width > floors[index]
        ]
        if not loose:
            break
        widths[max(loose, key=lambda index: widths[index])] -= 1
        excess -= 1

    return excess


def table(
        theme: TerminalTheme,
        columns: Sequence[Column],
        rows: Sequence[Sequence[Content] | Under],
        width: int,
) -> list[Text]:
    """
    Draw a table.

    When room is short, its gaps are tightened, then its least useful
    columns leave, then its free texts are folded. As a last resort every
    cell is folded: nothing is ever cut.

    Args:
        theme: The theme to take the colours from.
        columns: The columns, at least one.
        rows: The cells of each row, one per column, and lines under them.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    cells = [
        [wrap(paint(theme, (column.title, 'dim')), width)
         for column in columns],
        *([wrap(cell, width) for cell in row]
          for row in rows if not isinstance(row, Under)),
    ]
    widest = [
        max(line.cell_len for cell in stack for line in cell)
        for stack in zip(*cells, strict=True)
    ]
    floors = [
        min(column.fold or size, size)
        for column, size in zip(columns, widest, strict=True)
    ]

    kept = list(range(len(columns)))
    while total([floors[index] for index in kept], GAPS[1]) > width:
        rank = max(columns[index].rank for index in kept)
        if not rank:
            break
        kept = [index for index in kept if columns[index].rank != rank]

    sizes = [widest[index] for index in kept]
    limits = [floors[index] for index in kept]
    # A narrower gap is for what does not hold otherwise, or to save a fold
    tight = total(limits, GAPS[0]) > width or (
        total(sizes, GAPS[1]) <= width < total(sizes, GAPS[0])
    )
    gap = GAPS[tight]
    excess = shrink(sizes, limits, total(sizes, gap) - width)
    shrink(sizes, [NARROWEST] * len(kept), excess)

    def draw(row: Sequence[Content]) -> list[Text]:
        stacks = [
            wrap(row[index], size)
            for index, size in zip(kept, sizes, strict=True)
        ]
        lines = [
            Text(' ' * gap).join(
                align(cell, size, right=columns[index].right)
                for cell, size, index in zip(line, sizes, kept, strict=True)
            )
            for line in zip_longest(*stacks, fillvalue=Text())
        ]
        for line in lines:
            line.rstrip()
        return lines

    lines = draw([
        paint(theme, (column.title, 'dim')) for column in columns
    ])
    lines.append(
        paint(theme, ('─' * min(width, total(sizes, gap)), 'faint')),
    )
    for row in rows:
        if isinstance(row, Under):
            lines.extend(
                Text.assemble(' ' * row.indent, line)
                for line in wrap(row.content, width - row.indent)
            )
        else:
            lines.extend(draw(row))

    return lines
