"""Screens of the routines: what each one is about, and its steps."""
from collections.abc import Sequence
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.formatter import plural
from term_timer.interface.design.bricks.bar import bar
from term_timer.interface.design.bricks.frame import compact
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.status import KIND_LABELS
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import spread
from term_timer.interface.design.plain import plain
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
    width = compact(width)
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


class StepRow(NamedTuple):
    """A step of a routine, and its place in it."""

    rank: int
    total: int
    kind: str
    # Its session, its scramble or what it trains, when there is a name
    subject: str = ''
    # Attempts asked for, 0 without a limit
    times: int = 0

    @property
    def told(self) -> str:
        """What is done, and how many times."""
        times = hold(plural(self.times, 'time')) if self.times else ''

        return ', '.join(part for part in (self.subject, times) if part)


def draw_step(step: StepRow, theme: TerminalTheme, width: int) -> list[Text]:
    """
    Draw what parts a step from the one before it.

    Args:
        step: The step.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    colour = next(
        (label for kind, label in KIND_LABELS.items() if kind == step.kind),
        'bad',
    )
    title = paint(
        theme, ('▶ ', 'routine'),
        (hold(f'Step { step.rank }/{ step.total }'), 'bold text'),
        '  ', (step.kind.upper(), f'bold { colour }'),
        '  ', (step.told, 'text'),
    )
    title.rstrip()

    return [
        *([Text()] if step.rank > 1 else []),
        *spread(title, paint(theme, ('routine', 'dim')), width, 2),
        bar(theme, step.rank / step.total, width, 'routine'),
    ]


def plain_step(step: StepRow) -> list[str]:
    """
    Write which step starts, for a file.

    Args:
        step: The step.

    Returns:
        A line, after a blank one but for the first step.

    """
    words = f'Step { step.rank }/{ step.total } { step.kind } { step.told }'

    return [*([''] if step.rank > 1 else []), plain(words).rstrip()]
