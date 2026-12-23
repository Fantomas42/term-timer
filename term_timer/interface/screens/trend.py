"""Screen of the trends: the times and the averages following them."""
from collections.abc import Sequence

from rich.text import Text

from term_timer.annotations import GraphReport
from term_timer.annotations import GraphSeriesReport
from term_timer.constants import SECOND
from term_timer.formatter import cube_name
from term_timer.formatter import format_time
from term_timer.formatter import plural
from term_timer.interface.design.bricks.curve import Series
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.text import STANDARD_WIDTH
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.trend_graph import trend_graph
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme

# Lines of the curves, on a narrow screen and on another one
ROWS = (14, 18)


def has_trend(report: GraphReport) -> bool:
    """
    Tell whether there is a trend: a time alone has none.

    Returns:
        Whether two solves at least have a time.

    """
    return sum(1 for time in report['times'] if time) >= 2


def token(series: GraphSeriesReport) -> str:
    """
    Name an average.

    Returns:
        Its name in the theme, as ``ao5``.

    """
    return f'{ series["kind"] }{ series["size"] }'


def clock(time: int | None) -> str:
    """
    Spell a time.

    Returns:
        The time, DNF for zero, nothing where the solves are too few.

    """
    return '' if time is None else format_time(time).strip()


def seconds(times: Sequence[int | None]) -> list[float | None]:
    """
    Convert times to draw them.

    Returns:
        Seconds, None for a DNF: a gap in its line.

    """
    return [time / SECOND if time else None for time in times]


def draw_trend(  # ruff: ignore[too-many-parameters, too-many-positional-parameters]
        report: GraphReport,
        title: str,
        note: str,
        theme: TerminalTheme,
        width: int,
        noun: str = 'solve',
) -> list[Text]:
    """
    Draw the times and their averages, solve after solve.

    Args:
        report: The times and their averages.
        title: What the graph is about.
        note: Where the solves come from, empty to tell nothing.
        theme: The theme to take the colours from.
        width: Columns available.
        noun: What one of the solves is called.

    Returns:
        The lines, none wider than asked.

    """
    if not has_trend(report):
        return message(
            theme, 'none',
            paint(theme, ('A trend needs two solves with a time.', 'text')),
            width,
        )

    # The solves sharing a column show their extent, an average its mean
    curves = [Series(
        'Time', 'dim', seconds(report['times']),
        clock(report['times'][-1]), extent=True,
    )]
    for series in report['series']:
        values = seconds(series['values'])
        if any(values):
            name = token(series)
            curves.append(Series(
                name.capitalize(), name if name in theme else 'average',
                values, clock(series['values'][-1]),
            ))

    return frame(
        theme,
        paint(
            theme, (title, 'bold text'),
            (f' { cube_name(report["cube_size"]) }', 'dim'),
        ),
        trend_graph(
            theme, curves, inner(width),
            rows=ROWS[width >= STANDARD_WIDTH], legend='last values',
        ),
        width,
        foot=paint(
            theme, (f'{ note } · ' if note else '', 'dim'),
            (hold(plural(report['total'], noun)), 'text'),
        ),
        colour='accent',
    )


def plain_trend(command: str, report: GraphReport, note: str) -> list[str]:
    """
    Write the times and their averages for a file.

    Args:
        command: What the times are about.
        report: The times and their averages.
        note: Where the solves come from, empty to tell nothing.

    Returns:
        A line a solve, under the titles.

    """
    series = report['series']

    return [
        plain_heading(
            command, cube_name(report['cube_size']), *([note] if note else []),
        ),
        *plain_table(
            [
                Column('#', right=True), Column('Time', right=True),
                *(
                    Column(token(one).capitalize(), right=True)
                    for one in series
                ),
            ],
            [
                [str(rank), *map(clock, times)]
                for rank, times in enumerate(zip(
                    report['times'], *(one['values'] for one in series),
                    strict=True,
                ), 1)
            ],
        ),
    ]
