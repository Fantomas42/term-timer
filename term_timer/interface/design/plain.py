"""
Plain text: the data of a screen, for a file or another program.

Every column is there whatever the width, two spaces apart, and nothing is
folded nor cut: a line is a row.
"""
from collections.abc import Iterable
from collections.abc import Sequence
from typing import Final

from rich.cells import cell_len

from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.text import CONTROLS
from term_timer.interface.design.bricks.text import Content

GAP: Final = '  '

# What an empty cell holds, so that a row always has all its columns
NOTHING: Final = '-'


def plain(content: Content) -> str:
    """
    Read a content on a single line, without its colours.

    Args:
        content: What a brick would be given.

    Returns:
        Its words, a space apart: two would be read as another column.

    """
    return ' '.join(CONTROLS.sub(' ', str(content)).split())


def plain_heading(command: str, *details: str) -> str:
    """
    Tell what the lines that follow are.

    Args:
        command: The command that was run.
        details: The cube, the session, whatever was selected.

    Returns:
        The line, which starts like a comment.

    """
    return plain(f'# { ", ".join((command, *details)) }')


def plain_columns(
        rows: Iterable[Sequence[Content]],
        right: Sequence[bool],
) -> list[str]:
    """
    Align cells, each column taking the room it needs.

    Args:
        rows: The cells of each row.
        right: Whether each column goes to the right.

    Returns:
        A line a row.

    """
    cells = [[plain(cell) or NOTHING for cell in row] for row in rows]
    widths = [
        max(map(cell_len, column)) for column in zip(*cells, strict=True)
    ]

    lines = []
    for row in cells:
        line = []
        for cell, width, pushed in zip(row, widths, right, strict=True):
            blank = ' ' * (width - cell_len(cell))
            line.append(blank + cell if pushed else cell + blank)
        lines.append(GAP.join(line).rstrip())

    return lines


def plain_table(
        columns: Sequence[Column],
        rows: Iterable[Sequence[Content]],
) -> list[str]:
    """
    Write a table, with the columns and the rows of the brick.

    Args:
        columns: The columns, none of which ever leaves.
        rows: The cells of each row, one per column.

    Returns:
        The titles, then a line a row.

    """
    return plain_columns(
        [[column.title for column in columns], *rows],
        [column.right for column in columns],
    )


def plain_sheet(pairs: Iterable[tuple[str, Content]]) -> list[str]:
    """
    Write labels and values, with the pairs of the brick.

    Args:
        pairs: Each label with its value.

    Returns:
        A line a pair.

    """
    return plain_columns(pairs, (False, False))
