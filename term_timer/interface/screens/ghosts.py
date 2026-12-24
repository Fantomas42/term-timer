"""Screen of the ghost library: a row a scramble, and its time to beat."""
from collections.abc import Sequence
from dataclasses import replace
from typing import Final

from rich.text import Text

from term_timer.annotations import GhostReport
from term_timer.formatter import cube_name
from term_timer.formatter import format_time
from term_timer.formatter import plural
from term_timer.interface.design.bricks.frame import compact
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import Under
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.listing import INDENT
from term_timer.interface.screens.listing import scramble_room

COLUMNS: Final = (
    Column('#', right=True), Column('Key'), Column('To beat', right=True),
    Column('Attempts', right=True), Column('Scramble'),
)

# Characters of a key, enough to name a scramble: a file has them all
KEY_SHORT: Final = 8


def draw_ghosts(
        ghosts: Sequence[GhostReport],
        cube: int,
        note: str,
        theme: TerminalTheme,
        width: int,
) -> list[Text]:
    """
    Draw the library, scrambles under their rows when room is short.

    A scramble has two names: the rank of the solve it started from, when
    the selection holds it, and its key, that never changes.

    Args:
        ghosts: The scrambles raced, one at least.
        cube: The cube.
        note: Where the ranks come from, empty to tell nothing.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    room = inner(width)
    rows = [
        [
            paint(
                theme,
                (f'#{ ghost["id"] }', 'link') if ghost['id'] else ('—', 'dim'),
            ),
            paint(theme, (ghost['key'][:KEY_SHORT], 'comment')),
            paint(theme, (
                format_time(ghost['best']).strip(),
                'bold text' if ghost['best'] else 'dnf',
            )),
            paint(theme, (str(ghost['attempts']), 'text')),
            paint(theme, (ghost['scramble'], 'scramble')),
        ]
        for ghost in ghosts
    ]
    beside = scramble_room(rows, room, COLUMNS)

    body: list[Sequence[Content] | Under] = []
    for row in rows:
        if beside:
            body.append(row)
            continue
        *cells, scramble = row
        body.append(cells)
        if scramble:
            body.append(Under(scramble, INDENT))

    return frame(
        theme,
        paint(
            theme, ('Ghost library', 'bold text'),
            (f' { cube_name(cube) }', 'dim'),
        ),
        table(
            theme,
            [
                *COLUMNS[:-1],
                *([replace(COLUMNS[-1], fold=beside)] if beside else []),
            ],
            body, room,
        ),
        width,
        foot=paint(
            theme, (hold(plural(len(ghosts), 'scramble')), 'text'),
            (f' · # in { note }' if note else '', 'dim'), (' · ', 'dim'),
            (hold('term-timer ghost KEY'), 'link'),
        ),
        colour='accent', dot='ghost',
    )


def plain_ghosts(
        ghosts: Sequence[GhostReport], cube: int, note: str,
) -> list[str]:
    """
    Write the library for a file, with whole keys.

    Args:
        ghosts: The scrambles raced.
        cube: The cube.
        note: Where the ranks come from, empty to tell nothing.

    Returns:
        A line a scramble, under the titles.

    """
    return [
        plain_heading(
            'ghosts', cube_name(cube), *([f'# in { note }'] if note else []),
        ),
        *plain_table(COLUMNS, [
            [
                str(ghost['id'] or ''), ghost['key'],
                format_time(ghost['best']), str(ghost['attempts']),
                ghost['scramble'],
            ]
            for ghost in ghosts
        ]),
    ]
