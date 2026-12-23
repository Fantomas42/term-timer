"""
Catalogue of the terminal: every brick, at the width asked.

The page shows made up data: no file of the user is read.
"""
from collections.abc import Callable
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.frame import section
from term_timer.interface.design.bricks.keys import Key
from term_timer.interface.design.bricks.keys import keys
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.row import row
from term_timer.interface.design.bricks.sheet import sheet
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import Under
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import cut
from term_timer.interface.design.bricks.text import markup
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.theme import TerminalTheme

LONG_NAME: Final = 'reprise-phase-2-second-bloc-pll-et-f2l-lents'

SCRAMBLE: Final = "R2 U' F2 D L2 B2 U R2 F2 D' B2 L' D2 F U' B R' D F2 U2"


class Specimen(NamedTuple):
    """A brick, what it is for, and the drawing of an example."""

    title: str
    note: str
    draw: Callable[[TerminalTheme, int], list[Text]]


def draw_text(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show a text cut, folded, and coloured by its tags.

    Returns:
        The lines.

    """
    narrow = min(width, 30)

    return [
        cut(LONG_NAME, narrow),
        Text(),
        *wrap(LONG_NAME, narrow),
        Text(),
        *wrap(
            markup(
                theme,
                "y' [sexy-move]R U R' U'[/sexy-move]"
                " [slot-insert]R U' R'[/slot-insert]"
                " [pause].[/pause] [sledgehammer]R' F R F'[/sledgehammer]"
                ' [post-auf]U2[/post-auf]',
            ),
            narrow,
        ),
    ]


def draw_frame(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show a frame in each of its states, and a section.

    Returns:
        The lines.

    """
    lines: list[Text] = []
    for title, state, colour, foot in (
            ('Solve #7', 'solving', 'accent', 'under way'),
            ('Solve #7', 'new PB', 'good', ''),
            ('Solve #7', '+2', 'caution', ''),
            ('Solve #8', 'DNF', 'bad', ''),
            ('Session', 'at rest', 'line', ''),
    ):
        lines.extend(frame(
            theme, paint(theme, (title, 'bold text')),
            [paint(theme, (colour, 'dim'))],
            width,
            state=paint(
                theme, (state, 'dim' if colour == 'line' else colour),
            ),
            foot=paint(theme, (foot, 'dim')),
            colour=colour,
        ))

    return [
        *lines, Text(),
        *section(
            theme, 'Averages', width,
            paint(theme, ('1197', 'text'), (' solves', 'dim')),
        ),
    ]


def draw_sheet(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show the facts of a session.

    Returns:
        The lines.

    """
    return sheet(
        theme,
        [
            ('Session', paint(theme, (LONG_NAME, 'session'))),
            ('Total', paint(theme, ('1197', 'bold text'))),
            ('Mean', paint(theme, ('00:31.482', 'text'))),
            ('Best', paint(theme, ('00:19.870', 'bold good'))),
            ('Worst', paint(theme, ('01:12.045', 'bad'))),
            ('Deviation', paint(theme, ('5.21', 'text'), ('s', 'dim'))),
            ('Cube', paint(theme, ('GANi4_FB22', 'device'))),
        ],
        width,
    )


def draw_table(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show a table folding, one dropping columns, one with lines under rows.

    Returns:
        The lines.

    """
    room = inner(width)
    sessions = table(
        theme,
        [
            Column('Session', fold=14),
            Column('Total', right=True),
            Column('Connected', right=True),
            Column('Last solve'),
            Column('Best', right=True),
        ],
        [
            [
                paint(theme, (name, 'link')),
                paint(theme, (total, 'bold text')),
                paint(theme, (share, 'device')),
                paint(theme, (last, 'dim')),
                paint(theme, (best, 'good')),
            ]
            for name, total, share, last, best in (
                ('default', '1061', '93.5%', '2026-12-23 15:29', '00:19.870'),
                (LONG_NAME, '136', '100%', '2026-12-22 08:12', '00:27.104'),
            )
        ],
        room,
    )
    cases = table(
        theme,
        [
            Column('Case'),
            Column('Σ', right=True),
            Column('Freq.', right=True, rank=2),
            Column('Prob.', right=True, rank=4),
            Column('Reco', right=True),
            Column('Exec', right=True),
            Column('Time', right=True),
            Column('Ao5', right=True),
            Column('Ao12', right=True),
            Column('QTM', right=True, rank=3),
            Column('TPS', right=True, rank=2),
            Column('eTPS', right=True, rank=4),
        ],
        [
            [
                paint(theme, (value, name))
                for value, name in zip(
                    values,
                    ('link', 'text', 'good', 'dim', 'text', 'text',
                     'bold text', 'ao5', 'ao12', 'qtm', 'tps', 'tps-e'),
                    strict=True,
                )
            ]
            for values in (
                ('OLL 27', '24', '2.01%', '1.85%', '0.81', '1.42', '2.24',
                 '2.14', '2.22', '9.12', '4.14', '6.61'),
                ('OLL 54', '31', '2.59%', '1.85%', '1.44', '6.24', '7.68',
                 '5.67', '6.28', '20.87', '2.88', '3.62'),
            )
        ],
        room,
    )
    solves = table(
        theme,
        [
            Column('#', right=True), Column('Time', right=True),
            Column('Date'), Column('Flag'),
        ],
        [
            [
                paint(theme, ('#1197', 'link')),
                paint(theme, ('00:33.060', 'text')),
                paint(theme, ('2026-12-23 15:29', 'dim')),
                paint(theme, ('+2', 'bold plus-two')),
            ],
            Under(paint(theme, (SCRAMBLE, 'dim')), 7),
        ],
        room,
    )

    return [
        *frame(
            theme, paint(theme, ('Sessions', 'bold text')), sessions, width,
            foot=paint(theme, ('2 sessions', 'dim')), colour='accent',
        ),
        *frame(
            theme, paint(theme, ('OLL', 'bold text'), (' 57 cases', 'dim')),
            cases, width, dot='step-oll',
        ),
        *frame(theme, paint(theme, ('Solves', 'bold text')), solves, width),
    ]


def draw_row(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show the labelled lines of a session.

    Returns:
        The lines.

    """
    return [
        *row(
            theme, 'Scramble', paint(theme, (SCRAMBLE, 'bold text')), width,
        ),
        *row(theme, 'Cross', paint(
            theme, ('00:03.214', 'text'), ('  8 HTM', 'htm'),
        ), width, 'step-cross'),
        *row(theme, '', paint(
            theme, ('A white cross in two looks', 'comment'),
        ), width),
    ]


def draw_keys(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show the keys answering a solve, and those of the start of an attempt.

    Returns:
        The lines.

    """
    return [
        *keys(
            theme,
            [
                Key('any key', 'Save & next', 'U R F L B'),
                Key('d', 'DNF'),
                Key('2', '+2'),
                Key('r', 'Retry'),
                Key('z', 'Discard', 'M S'),
                Key('k', 'Discard & quit', 'E'),
                Key('q', 'Save & quit', 'D'),
                Key('?', 'Help'),
            ],
            width,
        ),
        Text(),
        *keys(theme, [Key('any key', 'Scrambled'), Key('q', 'Quit')], width),
    ]


def draw_message(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show each kind of message.

    Returns:
        The lines.

    """
    cube = ('GANi4_FB22', 'bold device')

    return [
        *message(theme, 'good', paint(
            theme, cube, ' connected ', ('· battery 87%', 'dim'),
        ), width),
        *message(theme, 'wait', paint(
            theme, 'Connecting to ', cube, '…',
        ), width),
        *message(theme, 'caution', paint(
            theme, ('The daemon runs an older code: ', 'caution'),
            ('term-timer daemon restart', 'link'),
        ), width),
        *message(theme, 'bad', paint(
            theme, ('The cube is gone. ', 'bad'),
            ('Any key to look for it, m to go on by hand, q to quit.', 'dim'),
        ), width),
        *message(theme, 'none', paint(
            theme, ('No solves match the specified filters.', 'dim'),
        ), width),
    ]


SPECIMENS: Final = (
    Specimen(
        'Text',
        'A plain string is never read as tags. A name too long is folded'
        ' after a hyphen, a trigger is not folded in its middle. Only what is'
        ' written in full elsewhere is cut.',
        draw_text,
    ),
    Specimen(
        'Frame',
        'Title on the left with its light, state on the right, foot at the'
        ' bottom. The colour tells the state. Under 80 columns, a rule.',
        draw_frame,
    ),
    Specimen(
        'Sheet',
        'Labels and values, in as many columns as the width allows.',
        draw_sheet,
    ),
    Specimen(
        'Table',
        'When room is short, the gaps are tightened, the least useful column'
        ' leaves, a free text is folded in its column.',
        draw_table,
    ),
    Specimen(
        'Row',
        'A labelled line of a session, its label in the gutter.',
        draw_row,
    ),
    Specimen(
        'Keys',
        'The key, the gesture of the cube, the action. Under 80 columns, the'
        ' gestures are left to the help.',
        draw_keys,
    ),
    Specimen(
        'Message',
        'A light and a sentence. The light can be told without its colour.',
        draw_message,
    ),
)


def catalogue_page(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show every brick.

    Args:
        theme: The theme to draw with.
        width: Columns available.

    Returns:
        The lines of the page, none wider than asked.

    """
    lines = [paint(
        theme, (theme.title, 'bold text'), (f' · { width } columns', 'dim'),
    )]
    for title, note, draw in SPECIMENS:
        lines.extend((
            Text(),
            *section(theme, title, width),
            *wrap(paint(theme, (note, 'dim')), width),
            Text(),
            *draw(theme, width),
        ))

    return lines
