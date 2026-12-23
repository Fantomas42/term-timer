"""Screen of a solve: its card, its cube and its reconstruction."""
from typing import Final
from typing import NamedTuple
from typing import cast

from cubing_algs.constants import FACE_ORDER
from cubing_algs.vcube import VCube
from rich.text import Text

from term_timer.config import STATS_SOLVE_METRICS
from term_timer.constants import DNF
from term_timer.formatter import cube_name
from term_timer.formatter import fluency_tone
from term_timer.formatter import format_grade
from term_timer.formatter import format_session_name
from term_timer.formatter import format_time
from term_timer.formatter import local_date
from term_timer.formatter import score_tone
from term_timer.interface.design.bricks.beside import beside
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.sheet import sheet
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.text import STANDARD_WIDTH
from term_timer.interface.design.bricks.text import flow
from term_timer.interface.design.bricks.text import linked
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_sheet
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.reconstruction import NOTHING
from term_timer.interface.screens.reconstruction import draw_steps
from term_timer.interface.screens.reconstruction import plain_steps
from term_timer.interface.screens.scramble import draw_scrambled
from term_timer.interface.screens.scramble import scrambling
from term_timer.solve import Solve

# Columns of the card next to the reconstruction, and those from which
# both hold without a figure of the reconstruction leaving
CARD_WIDTH: Final = 66
BESIDE_WIDTH: Final = 140

# A value, in parts of one colour each
type Parts = list[tuple[str, str]]
type Facts = list[tuple[str, Parts]]


class DetailView(NamedTuple):
    """What to show of a solve."""

    cube: bool = True
    reconstruction: bool = True


def identity(solve: Solve) -> Facts:
    """
    Tell where a solve comes from.

    Returns:
        Each label and its value.

    """
    facts: Facts = [
        ('Date', [(local_date(solve.date), 'text')]),
        ('Session', [(format_session_name(solve.session), 'session')]),
    ]
    if solve.device:
        facts.append(('Cube', [(solve.device, 'device')]))
    if solve.timer:
        facts.append(('Timer', [(solve.timer, 'timer')]))

    return facts


def grade(score: float) -> Parts:
    """
    Tell a score.

    Returns:
        Its letter, then its value.

    """
    letter = format_grade(score)

    return [
        (letter, f'bold grade_{ letter.lower() }'),
        (f' { score:.2f}', score_tone(score)),
    ]


def share(solve: Solve, name: str, time: int, percent: float) -> Parts:
    """
    Tell the time taken by a part of the work, and judge its share.

    Returns:
        The time, then the share.

    """
    tone = 'dim'
    if solve.method_applied:
        tone = solve.method_applied.normalize_value(
            'solve', name, percent, tone,
        )

    return [
        (format_time(time, allow_dnf=False).strip(), 'text'),
        (f' { percent:.2f}%', tone),
    ]


def overhead(solve: Solve) -> Parts:
    """
    Tell the quarter turns done for nothing.

    Returns:
        Their number, then where they were done.

    """
    if not solve.all_missed_moves:
        return [('Optimal execution', 'good')]

    parts = [(f'{ solve.all_missed_moves } QTM', 'bad')]
    if solve.execution_missed_moves:
        parts.append((
            f' (+{ solve.execution_missed_moves } execution)',
            'exec-overhead',
        ))
    if solve.transition_missed_moves:
        parts.append((
            f' (+{ solve.transition_missed_moves } transition)',
            'trans-overhead',
        ))

    return parts


def count(value: int, caution: int, bad: int | None = None) -> Parts:
    """
    Tell how many times something better avoided was done.

    Args:
        value: The number of times.
        caution: Number over which it is worth a look.
        bad: Number over which it is too much, None for no such number.

    Returns:
        The number, or that there is none.

    """
    tone = 'good'
    if value > caution:
        tone = 'caution'
    if bad is not None and value > bad:
        tone = 'bad'

    return [(str(value) if value else 'None', tone)]


def grades(solve: Solve) -> Facts:
    """
    Tell what the solve is worth.

    Returns:
        Each label and its value, nothing for a solve not analysed.

    """
    if not solve.analysable or solve.method_applied is None:
        return []

    return [
        ('Grade', grade(cast('float', solve.score))),
        (
            f'Grade { solve.method_analyser.name }',
            grade(solve.method_applied.score),
        ),
    ]


def measures(solve: Solve) -> Facts:
    """
    Tell how the solve was turned.

    Returns:
        Each label and its value, nothing for a solve not analysed.

    """
    if not solve.analysable:
        return []

    moves: Parts = []
    for metric in STATS_SOLVE_METRICS:
        blank = ' ' if moves else ''
        moves.append((
            f'{ blank }{ solve.metrics[metric] } { metric.upper() }', metric,
        ))

    facts: Facts = [
        ('Recognition', share(
            solve, 'recognition',
            solve.recognition_time, solve.recognition_percent,
        )),
        ('Execution', share(
            solve, 'execution',
            solve.execution_time, solve.execution_percent,
        )),
        ('Moves', moves),
        ('Speed', [(f'{ solve.tps:.2f} TPS', 'tps')]),
        ('Overhead', overhead(solve)),
        ('Fluency', [
            (f'{ solve.fluency }%', fluency_tone(solve.fluency)),
        ] if solve.fluency > 0 else []),
        ('Pauses', count(solve.execution_pauses, 0)),
    ]
    if solve.rotations:
        facts.append(('Rotations', count(solve.rotations, 0, 3)))
    facts.append(('AUF', count(solve.aufs, 2, 5)))

    return facts


def texts(solve: Solve) -> Facts:
    """
    Tell what takes whole lines.

    Returns:
        The comment, if there is one, and the scramble.

    """
    facts: Facts = []
    if solve.comment:
        facts.append(('Comment', [(solve.comment, 'comment')]))
    facts.append(('Scramble', [(str(solve.scramble), 'bold moves')]))

    return facts


def pages(solve: Solve) -> list[tuple[str, str]]:
    """
    Tell where the reconstruction can be played.

    Returns:
        The name and the address of each page.

    """
    return [
        ('Term-Timer', solve.link_term_timer),
        ('alg.cubing.net', solve.link_alg_cubing),
        ('cubedb.net', solve.link_cube_db),
    ]


def flag_colour(solve: Solve) -> str:
    """
    Choose the colour of the penalty of a solve.

    Returns:
        A name of the theme.

    """
    return 'dnf' if solve.flag == DNF else 'plus-two'


def scrambled(solve: Solve) -> VCube:
    """
    Scramble a cube as it was before a solve.

    Returns:
        The cube.

    """
    cube = VCube(size=solve.cube_size)
    cube.rotate(solve.scramble)

    return cube


def draw_facts(
        facts: Facts, theme: TerminalTheme, width: int,
        columns: int | None = None,
) -> list[Text]:
    """
    Draw labels and their values.

    Returns:
        The lines, none wider than asked.

    """
    return sheet(
        theme,
        [
            (label, paint(theme, *(parts or [(NOTHING, 'dim')])))
            for label, parts in facts
        ],
        width, columns,
    )


def draw_card(
        solve: Solve, view: DetailView, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw what is known of a solve, then its cube scrambled.

    Args:
        solve: The solve, analysed if it has its moves.
        view: What to show of it.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    blocks = [
        draw_facts([*identity(solve), *grades(solve)], theme, width, 2),
        draw_facts(measures(solve), theme, width, 2),
        draw_facts(texts(solve), theme, width, 1),
    ]
    if view.cube:
        blocks.append(draw_scrambled(
            scrambled(solve), solve.scramble, 'UF', theme, width,
        ))

    first, *others = [block for block in blocks if block]

    return [*first, *(line for block in others for line in (Text(), *block))]


def draw_detail(
        solve: Solve, view: DetailView, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw a solve, its reconstruction next to its card on a large screen.

    Args:
        solve: The solve, analysed if it has its moves.
        view: What to show of it.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    rebuilt = view.reconstruction and solve.method_applied is not None
    large = rebuilt and width >= BESIDE_WIDTH
    sides = width >= STANDARD_WIDTH
    left = CARD_WIDTH if large else width
    right = width - left - 1 if large else width

    title = paint(
        theme, (f'Solve #{ solve.solve_id }', 'bold text'),
        (f'  { format_time(solve.time).strip() }', 'bold time'),
    )
    if solve.flag:
        title = paint(
            theme, title, ' ', (solve.flag, f'bold { flag_colour(solve) }'),
        )
    card = draw_card(solve, view, theme, inner(left, sides=sides))
    steps: list[Text] = []
    if rebuilt:
        room = inner(right, sides=sides)
        steps = [
            *draw_steps(solve, theme, room),
            Text(),
            *flow([
                paint(theme, linked(theme, name, url), (' ↗', 'dim'))
                for name, url in pages(solve)
            ], room),
        ]
    if large:
        height = max(len(card), len(steps))
        card += [Text()] * (height - len(card))
        steps += [Text()] * (height - len(steps))

    frames = [frame(
        theme, title, card, left,
        state=paint(theme, (cube_name(solve.cube_size), 'dim')),
        colour='accent', sides=sides,
    )]
    if rebuilt:
        frames.append(frame(
            theme,
            paint(
                theme, ('Reconstruction', 'bold text'),
                (f' { solve.method_analyser.name }', 'dim'),
            ),
            steps, right, sides=sides,
        ))
    if large:
        return beside(frames, width, gap=1)

    return [line for drawn in frames for line in drawn]


def plain_facts(facts: Facts) -> list[tuple[str, str]]:
    """
    Spell labels and their values.

    Returns:
        The pairs, without their colours.

    """
    return [
        (label, ''.join(text for text, _ in parts)) for label, parts in facts
    ]


def plain_cube(solve: Solve) -> list[str]:
    """
    Write a cube scrambled, a column a face.

    Returns:
        The faces, then their facelets row by row.

    """
    state = scrambled(solve).state
    size = solve.cube_size
    face = size * size
    rows = [
        [
            state[start + rank * size:start + (rank + 1) * size]
            for start in range(0, len(state), face)
        ]
        for rank in range(size)
    ]

    return plain_table([Column(name) for name in FACE_ORDER], rows)


def plain_detail(solve: Solve, view: DetailView) -> list[str]:
    """
    Write a solve for a file.

    Args:
        solve: The solve, analysed if it has its moves.
        view: What to show of it.

    Returns:
        Its card, its cube, its steps, and the pages playing them.

    """
    facts: Facts = [('Time', [(format_time(solve.time).strip(), '')])]
    if solve.flag:
        facts.append(('Flag', [(solve.flag, '')]))
    facts += [
        *identity(solve), *grades(solve), *measures(solve), *texts(solve),
    ]
    lines = [plain_heading(
        'detail', cube_name(solve.cube_size), f'#{ solve.solve_id }',
    )]
    if view.cube:
        done = scrambling(solve.scramble, solve.cube_size)
        facts.append(('Scrambled', [
            (done.share, ''), (' EO' if done.edges_oriented else '', ''),
        ]))
    lines += plain_sheet(plain_facts(facts))
    if view.cube:
        lines += ['', *plain_cube(solve)]
    if view.reconstruction and solve.method_applied is not None:
        lines += ['', *plain_steps(solve), '', *plain_sheet(pages(solve))]

    return lines
