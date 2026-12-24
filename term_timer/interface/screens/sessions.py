"""Screen of the sessions: what each one holds, a frame a cube."""
from collections.abc import Sequence
from itertools import groupby
from operator import itemgetter

from rich.text import Text

from term_timer.annotations import SessionReport
from term_timer.formatter import cube_name
from term_timer.formatter import format_float
from term_timer.formatter import format_session_name
from term_timer.formatter import format_term_timer_session_url
from term_timer.formatter import format_time
from term_timer.formatter import local_date
from term_timer.formatter import plural
from term_timer.interface.design.bricks.frame import compact
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import STANDARD_WIDTH
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import linked
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme

# Columns the name of a session can be folded down to
NARROWEST_NAME = 14


def connected(report: SessionReport) -> float:
    """
    Measure the solves made with a connected cube.

    Returns:
        Their share, in percent.

    """
    return report['advanced'] / report['total'] * 100


def draw_cube(
        cube: int,
        sessions: Sequence[SessionReport],
        theme: TerminalTheme,
        width: int,
) -> list[Text]:
    """
    Draw the sessions of a cube.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    narrow = width < STANDARD_WIDTH
    # The century leaves when room is short
    start = 2 if narrow else 0
    solves = sum(report['total'] for report in sessions)

    return frame(
        theme,
        paint(
            theme, ('Sessions', 'bold text'), (f' { cube_name(cube) }', 'dim'),
        ),
        table(
            theme,
            [
                Column('Session', fold=NARROWEST_NAME),
                Column('Total', right=True),
                Column('Conn.' if narrow else 'Connected', right=True),
                Column('Last solve'),
                Column('Best', right=True),
            ],
            [
                [
                    linked(
                        theme, format_session_name(report['name']),
                        format_term_timer_session_url(cube, report['name']),
                    ),
                    paint(theme, (str(report['total']), 'bold text')),
                    paint(theme, (
                        f'{ format_float(connected(report)) }%', 'device',
                    )),
                    paint(theme, (local_date(report['last'])[start:], 'dim')),
                    paint(theme, (
                        format_time(report['best']).strip(),
                        'best' if report['best'] else 'dnf',
                    )),
                ]
                for report in sessions
            ],
            inner(width),
        ),
        width,
        foot=paint(
            theme, (hold(plural(len(sessions), 'session')), 'dim'),
            (' · ', 'dim'),
            (hold(plural(solves, 'solve')), 'text'),
        ),
        colour='accent',
    )


def draw_sessions(
        sessions: Sequence[SessionReport], theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw every session.

    Args:
        sessions: The sessions, those of a cube next to each other.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    return [
        line
        for cube, reports in groupby(
            sessions, key=itemgetter('cube_size'),
        )
        for line in draw_cube(cube, list(reports), theme, width)
    ]


def plain_sessions(sessions: Sequence[SessionReport]) -> list[str]:
    """
    Write every session for a file, in a single table.

    Args:
        sessions: The sessions.

    Returns:
        A line a session, under the titles.

    """
    return [
        plain_heading('index'),
        *plain_table(
            [
                Column('Cube'),
                Column('Session'),
                Column('Total', right=True),
                Column('Connected', right=True),
                Column('Last solve'),
                Column('Best', right=True),
            ],
            [
                [
                    cube_name(report['cube_size']),
                    format_session_name(report['name']),
                    str(report['total']),
                    f'{ connected(report):.2f}%',
                    local_date(report['last']),
                    format_time(report['best']),
                ]
                for report in sessions
            ],
        ),
    ]
