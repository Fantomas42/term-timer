"""
Catalogue of the terminal: every brick, at the width asked.

The page shows made up data: no file of the user is read.
"""
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from datetime import timedelta
from math import sin
from typing import Final
from typing import NamedTuple

from cubing_algs.vcube import VCube
from rich.text import Text

from term_timer.interface.design.bricks.bar import Split
from term_timer.interface.design.bricks.bar import progress
from term_timer.interface.design.bricks.bar import step_bar
from term_timer.interface.design.bricks.beside import beside
from term_timer.interface.design.bricks.cube import CUBE_LOOK
from term_timer.interface.design.bricks.cube import cube
from term_timer.interface.design.bricks.curve import Series
from term_timer.interface.design.bricks.finding import finding
from term_timer.interface.design.bricks.finding import finding_place
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.frame import living_frame
from term_timer.interface.design.bricks.frame import section
from term_timer.interface.design.bricks.gap import gap
from term_timer.interface.design.bricks.gap import gap_bar
from term_timer.interface.design.bricks.grid import grid
from term_timer.interface.design.bricks.keys import Key
from term_timer.interface.design.bricks.keys import keys
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.row import row
from term_timer.interface.design.bricks.scale import Band
from term_timer.interface.design.bricks.scale import scale
from term_timer.interface.design.bricks.sheet import sheet
from term_timer.interface.design.bricks.solve_graph import Stretch
from term_timer.interface.design.bricks.solve_graph import solve_graph
from term_timer.interface.design.bricks.status import Status
from term_timer.interface.design.bricks.status import status
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import Under
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import cut
from term_timer.interface.design.bricks.text import markup
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.bricks.trend_graph import trend_graph
from term_timer.interface.design.theme import TerminalTheme

LONG_NAME: Final = 'reprise-phase-2-second-bloc-pll-et-f2l-lents'

SCRAMBLE: Final = "R2 U' F2 D L2 B2 U R2 F2 D' B2 L' D2 F U' B R' D F2 U2"

MILLISECOND: Final = 1_000_000

SPLITS: Final = tuple(
    Split(
        name, colour, recognition * MILLISECOND, execution * MILLISECOND,
        group,
    )
    for name, colour, recognition, execution, group in (
        ('Cross', 'step-cross', 0, 4170, ''),
        ('F2L 1', 'step-f2l', 1860, 3060, 'F2L'),
        ('F2L 2', 'step-f2l-even', 1290, 1500, 'F2L'),
        ('F2L 3', 'step-f2l', 1170, 2490, 'F2L'),
        ('F2L 4', 'step-f2l-even', 1050, 4170, 'F2L'),
        ('OLL', 'step-oll', 960, 2190, ''),
        ('PLL', 'step-pll', 1180, 1880, ''),
    )
)

CONNECTED: Final = Status(
    kind='solve', name='reprise-lent', count='7/10',
    cube='GANi4_FB22', battery=87, gyroscope=True, hold='DF',
)

# Every state of the status bar worth a look
BARS: Final = (
    ('at rest', CONNECTED),
    ('long name, routine, metronome', replace(
        CONNECTED, name=LONG_NAME, routine='3/4', count='12/50',
        metronome=0.5,
    )),
    ('front supposed', replace(CONNECTED, hold='DF?')),
    ('held otherwise', replace(CONNECTED, hold='UR', turned=True)),
    ('free play', replace(CONNECTED, free_play=True)),
    ('battery low', replace(CONNECTED, battery=24)),
    ('battery critical, older code', replace(
        CONNECTED, battery=12, daemon='outdated',
    )),
    ('cube lost', replace(CONNECTED, cube_lost=True)),
    ('cube lost in free play', replace(
        CONNECTED, cube_lost=True, free_play=True,
    )),
    ('daemon lost', replace(CONNECTED, daemon='gone')),
    ('by hand, 7x7x7', Status(
        kind='solve', name='default', size='7x7x7', count='#12',
        inspection=15,
    )),
    ('daily', replace(
        CONNECTED, kind='daily', name='2026-12-23', count='#1',
    )),
    ('ghost', replace(CONNECTED, kind='ghost', name='#500', count='#4')),
    ('train', replace(
        CONNECTED, kind='train', name='CFOP/PLL', count='#1',
        gyroscope=False,
    )),
    ('drill, in a routine', replace(
        CONNECTED, kind='drill', name="R U R' U'", count='18/50',
        routine='2/4',
    )),
    ('battle', replace(CONNECTED, kind='battle', name='K7QM', count='3/5')),
    ('battle without a cube, its arena lost', Status(
        kind='battle', name='K7QM', daemon='gone',
    )),
)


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
    lines = living_frame(
        theme, paint(theme, ('Solve #7', 'bold text')),
        [paint(theme, ('written over in place', 'dim'))],
        width,
        state=paint(theme, ('solving', 'accent')),
    )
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


def draw_beside(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show two tables sharing the width, or not.

    Returns:
        The lines.

    """
    return beside(
        [
            table(
                theme, [Column('Average'), Column('Best', right=True)],
                [['Ao5', '00:21.432'], ['Ao12', '00:26.608']], width,
            ),
            table(
                theme,
                [
                    Column('Extreme'), Column('Single', right=True),
                    Column('Of three', right=True), Column('Gap', right=True),
                ],
                [
                    ['Best', '00:04.490', '00:09.198', '+4.71'],
                    ['Worst', '01:12.121', '01:08.593', '-3.53'],
                ],
                width,
            ),
        ],
        width,
    )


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


def draw_bar(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show the steps of a solve, and a progress.

    Returns:
        The lines.

    """
    return [
        *step_bar(theme, SPLITS, width),
        Text(),
        *progress(theme, 7, 19, width, 'applied'),
    ]


def draw_gap(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show the gaps of a race against a ghost, step by step.

    Returns:
        The lines.

    """
    gaps = (
        ('Cross', 'step-cross', -412), ('F2L 1', 'step-f2l', -1230),
        ('F2L 2', 'step-f2l-even', 0), ('OLL', 'step-oll', 640),
        ('PLL', 'step-pll', 95),
    )
    largest = max(abs(delta) for _, _, delta in gaps) * MILLISECOND

    return table(
        theme,
        [Column('Step'), Column('Gap', right=True), Column('')],
        [
            [
                paint(theme, (name, colour)),
                gap(theme, delta * MILLISECOND),
                gap_bar(theme, delta * MILLISECOND, largest, 29),
            ]
            for name, colour, delta in gaps
        ],
        width,
    )


def draw_finding(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show the findings of a step, one of each severity.

    Returns:
        The lines.

    """
    return [
        *finding_place(
            theme, 'PLL', '1.18s', width, 'term-timer train -s pll -c "T"',
        ),
        *finding(
            theme, 'critical', '2 missed moves in PLL.', '0.71s',
            ['Drill the case slowly until it goes without a mistake.'], width,
        ),
        *finding(
            theme, 'high',
            'PLL recognition is 38.4% of step time (norm 10%).', '0.31s',
            [
                'Read the PLL during OLL execution, to start it at once.',
                'Practice 2-side recognition: headlights, blocks, bars.',
            ],
            width,
        ),
        *finding(
            theme, 'medium', 'PLL took 14.2% of solve time (norm 12%).',
            '0.14s', [], width,
        ),
        *finding(theme, 'low', 'One AUF too many.', '0.02s', [], width),
    ]


def draw_grid(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show an attendance across a change of year, today still to be played.

    Returns:
        The lines.

    """
    today = date(2027, 1, 14)
    days = {
        today - timedelta(days=back): 1 + back * back % 7
        for back in range(1, 222)
        if back % 9
    }

    return grid(theme, days, today, width)


def draw_cube(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show a scrambled cube in both layouts, a case, and a large cube.

    Returns:
        The lines.

    """
    small = VCube()
    small.rotate(SCRAMBLE)
    large = VCube(size=7)
    large.rotate(SCRAMBLE)
    note = paint(theme, ('93.75%', 'bold scrambled'))

    return [
        *cube(small, width, note=note, look=CUBE_LOOK._replace(linear=True)),
        Text(),
        *cube(small, width, note=note, look=CUBE_LOOK._replace(linear=False)),
        Text(),
        *cube(small, width, mode='pll'),
        Text(),
        *cube(large, width, look=CUBE_LOOK._replace(linear=True)),
    ]


def draw_scale(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show the score of an attempt among the ratings.

    Returns:
        The lines.

    """
    return scale(
        theme, 0.58,
        [
            Band('Easy', 'easy', 0.5), Band('Good', 'good', 1),
            Band('Hard', 'hard', 1.5), Band('Again', 'again', 2),
        ],
        width,
    )


def draw_solve_graph(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show the turns per second along a solve, with a made up curve.

    Returns:
        The lines.

    """
    return solve_graph(
        theme, 'Turns per second',
        [
            Series('Without the recognition', 'tps-e', [
                4.1 + 2 * sin(index * 0.7) for index in range(40)
            ]),
            Series('TPS', 'tps', [
                3.2 + 2 * sin(index * 0.7) for index in range(40)
            ]),
        ],
        width, unit='TPS', whole=2.86,
        steps=[
            Stretch(
                split.name, split.colour, split.recognition + split.execution,
            )
            for split in SPLITS
        ],
    )


def draw_trend_graph(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show many solves with two averages, and a few with a DNF and a mean.

    Returns:
        The lines.

    """
    times = [
        34 - index / 90 + 5 * sin(index * 1.7) + 2 * sin(index * 0.05)
        for index in range(600)
    ]

    def average(size: int) -> list[float | None]:
        return [
            sum(times[index - size:index]) / size if index >= size else None
            for index in range(1, len(times) + 1)
        ]

    series = [
        Series('Time', 'dim', times, f'{ times[-1]:.2f}', extent=True),
        *(
            Series(f'Ao{ size }', f'ao{ size }', values, f'{ values[-1]:.2f}')
            for size in (5, 12) for values in [average(size)]
        ),
    ]
    few = [0.92, 0.84, None, 0.99, 0.81, 0.72, 0.79]

    return [
        *trend_graph(
            theme, series, width, rows=14, legend='last values',
        ),
        Text(),
        *trend_graph(
            theme, [Series('Rep times', 'accent', few)], width,
            rows=5, digits=2, mean=0.845, unit='s',
        ),
    ]


def draw_status(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show the status bar in each state worth a look.

    Returns:
        The lines.

    """
    lines = []
    for title, state in BARS:
        lines.append(paint(theme, (title, 'dim')))
        lines.extend(status(theme, state, width))

    return lines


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
        'Beside',
        'Blocks sharing the width, one under the other without room.',
        draw_beside,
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
    Specimen(
        'Bar',
        'The steps of a solve, dashed while looking and full while turning.'
        ' The same bar tells a share or a progress.',
        draw_bar,
    ),
    Specimen(
        'Gap',
        'A race against a ghost: ahead on the left, behind on the right. The'
        ' sign tells it without the colour.',
        draw_gap,
    ),
    Specimen(
        'Finding',
        'Severity, cost, advice, and what to run. The squares tell the'
        ' severity without the colour.',
        draw_finding,
    ),
    Specimen(
        'Grid',
        'The attendance, a column a week. The day in progress is not missed'
        ' yet.',
        draw_grid,
    ),
    Specimen(
        'Cube',
        'Drawn by cubing_algs with the palette of [cube], in a line or'
        ' unfolded. Its faces are stacked when there is no room.',
        draw_cube,
    ),
    Specimen(
        'Scale',
        'A value among the bands it can fall in, told by its number too.',
        draw_scale,
    ),
    Specimen(
        'Solve graph',
        'A value along a solve, over its steps. Their names leave their'
        ' places when one does not fit.',
        draw_solve_graph,
    ),
    Specimen(
        'Trend graph',
        'Solves in their order. A column holding several of them shows the'
        ' extent of the times, and the mean of an average. A DNF is a gap.',
        draw_trend_graph,
    ),
    Specimen(
        'Status bar',
        'Tags for the kind of session and the alerts, a single one at rest.'
        ' Texts are shortened first, then the least useful leaves. A cube or'
        ' a daemon lost and a battery running out always stay.',
        draw_status,
    ),
)


def catalogue_blocks(theme: TerminalTheme, width: int) -> list[list[Text]]:
    """
    Show every brick, each one apart.

    Args:
        theme: The theme to draw with.
        width: Columns available.

    Returns:
        The head of the page, then the lines of each specimen.

    """
    return [
        [paint(
            theme, (theme.title, 'bold text'),
            (f' · { width } columns', 'dim'),
        )],
        *(
            [
                Text(),
                *section(theme, title, width),
                *wrap(paint(theme, (note, 'dim')), width),
                Text(),
                *draw(theme, width),
            ]
            for title, note, draw in SPECIMENS
        ),
    ]


def catalogue_page(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show every brick.

    Args:
        theme: The theme to draw with.
        width: Columns available.

    Returns:
        The lines of the page, none wider than asked.

    """
    return [line for block in catalogue_blocks(theme, width) for line in block]
