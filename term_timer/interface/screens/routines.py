"""Screen of the routines: what each one is about."""
from collections.abc import Sequence
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.formatter import plural
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme

# The name and the comment can be folded down to these columns
COLUMNS: Final = (
    Column('Name', fold=14), Column('Steps', right=True),
    Column('Comment', fold=20),
)


class RoutineRow(NamedTuple):
    """A routine, named the way it is run."""

    name: str
    steps: int
    comment: str


def draw_routines(
        routines: Sequence[RoutineRow],
        place: str,
        theme: TerminalTheme,
        width: int,
) -> list[Text]:
    """
    Draw the routines.

    Args:
        routines: The routines, at least one.
        place: The directory they are in.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    return frame(
        theme,
        paint(theme, ('Routines', 'bold text')),
        table(
            theme, COLUMNS,
            [
                [
                    paint(theme, (row.name, 'routine')),
                    paint(theme, (str(row.steps), 'text')),
                    paint(theme, (row.comment, 'comment')),
                ]
                for row in routines
            ],
            inner(width),
        ),
        width,
        state=paint(theme, (place, 'dim')),
        foot=paint(
            theme, (hold(plural(len(routines), 'routine')), 'text'),
            (' · ', 'dim'), (hold('term-timer routine NAME'), 'link'),
        ),
        colour='accent',
    )


def plain_routines(routines: Sequence[RoutineRow], place: str) -> list[str]:
    """
    Write the routines for a file.

    Args:
        routines: The routines.
        place: The directory they are in.

    Returns:
        A line a routine, under the titles.

    """
    return [
        plain_heading('routine', place),
        *plain_table(
            COLUMNS,
            [[row.name, str(row.steps), row.comment] for row in routines],
        ),
    ]
