"""Screen of the reconstruction of a solve: its steps and their moves."""
from collections.abc import Sequence
from dataclasses import replace
from itertools import cycle
from typing import Final
from typing import NamedTuple

from cubing_algs.cases import get_case
from cubing_algs.transform.auf import remove_auf_moves
from rich.text import Text

from term_timer.formatter import fluency_tone
from term_timer.formatter import format_duration
from term_timer.formatter import format_step_moves
from term_timer.formatter import format_term_timer_case_url
from term_timer.interface.design.bricks.bar import Split
from term_timer.interface.design.bricks.bar import step_bar
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import Under
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import linked
from term_timer.interface.design.bricks.text import markup
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_sheet
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.methods.annotations import StepSummary
from term_timer.solve import Solve

# What a cell without a value holds on a screen
NOTHING: Final = '—'

SKIPPED: Final = 'SKIP'

# The shares of the recognition and of the execution leave first
COLUMNS: Final = (
    Column('Step'), Column('HTM', right=True),
    Column('Reco', right=True), Column('Reco%', right=True, rank=3),
    Column('Exec', right=True), Column('Exec%', right=True, rank=3),
    Column('Time', right=True), Column('Time%', right=True, rank=1),
    Column('TPS', right=True), Column('eTPS', right=True, rank=2),
    Column('Flu.', right=True),
)

# Columns left empty before the moves of a step, and from which width
INDENT: Final = 7
NARROW_INDENT: Final = 2
ROOMY_WIDTH: Final = 68

# Steps of the methods, in the colours of those of CFOP
STEP_COLOURS: Final = {
    'F2L': 'step-f2l', 'OLL': 'step-oll', 'PLL': 'step-pll',
    'FL': 'step-cross', 'SL': 'step-f2l', 'LL': 'step-pll',
}


class StepRow(NamedTuple):
    """How a step went, its times in nanoseconds."""

    name: str
    kind: str
    colour: str
    htm: int = 0
    htm_tone: str = 'text'
    recognition: int = 0
    recognition_percent: float = 0.
    execution: int = 0
    execution_percent: float = 0.
    time: int = 0
    time_percent: float = 0.
    time_tone: str = 'dim'
    tps: float = 0.
    execution_tps: float = 0.
    # 0 when the moves are too few
    fluency: int = 0
    fluency_tone: str = ''
    # With the tags of the triggers, of the pauses and of the adjustments
    moves: str = ''
    case: str = ''
    page: str = ''
    remarks: Sequence[str] = ()
    # Quarter turns lost between this step and the one before
    lost: int = 0


def step_colours(names: Sequence[str]) -> list[str]:
    """
    Choose the colour of each step, two pairs in a row having their own.

    Args:
        names: Names of the steps, in their order.

    Returns:
        A name of the theme for each.

    """
    pairs = cycle(('step-f2l', 'step-f2l-even'))

    return [
        next(pairs) if name.startswith('F2L ')
        else 'step-cross' if 'Cross' in name
        else STEP_COLOURS.get(name, 'step')
        for name in names
    ]


def step_case(step: StepSummary) -> tuple[str, str, list[str]]:
    """
    Tell what is worth a remark next to the moves of a step.

    Returns:
        Name of the case and its page, empty without a case, then the
        slots, the adjustments and the moves over the best algorithm.

    """
    remarks = [', '.join(step['case_infos'])] if step['case_infos'] else []
    for turns, when in zip(step['aufs'], ('pre', 'post'), strict=True):
        if turns:
            remarks.append(f'+{ turns } { when }-AUF')
    if not step['case']:
        return '', '', remarks

    case = get_case(step['name'].split(' ')[0], step['case'])
    if case.optimal_htm:
        over = step['moves_prettified'].transform(
            remove_auf_moves,
        ).metrics.htm - case.optimal_htm
        if over > 0:
            remarks.append(f'+{ over } oHTM')

    return case.pretty_name, format_term_timer_case_url(case), remarks


def step_rows(solve: Solve) -> list[StepRow]:
    """
    Read how each step of a solve went.

    Args:
        solve: The solve, analysed here or by the daemon.

    Returns:
        A row a step, none for a solve without its moves.

    """
    method = solve.method_applied
    if method is None:
        return []

    rows = []
    steps = method.summary
    colours = step_colours([step['name'] for step in steps])
    for index, (step, colour) in enumerate(zip(steps, colours, strict=True)):
        name = step['name']
        if step['type'] == 'skipped':
            rows.append(StepRow(name, 'skipped', colour))
            continue

        whole = step['type'] == 'virtual'
        htm = step['moves_prettified'].metrics.htm
        fluency = solve.compute_fluency(step['moves'])
        case, page, remarks = ('', '', []) if whole else step_case(step)
        rows.append(StepRow(
            name, step['type'], colour,
            htm=htm,
            htm_tone=method.normalize_value('moves', name, htm, 'text'),
            recognition=step['recognition'],
            recognition_percent=step['recognition_percent'],
            execution=step['execution'],
            execution_percent=step['execution_percent'],
            time=step['total'],
            time_percent=step['total_percent'],
            time_tone=method.normalize_value(
                'percent', name, step['total_percent'], 'dim',
            ),
            tps=solve.compute_tps(step['qtm'], step['total']),
            execution_tps=solve.compute_tps(
                step['qtm'], step['execution'] or step['total'],
            ),
            fluency=max(fluency, 0),
            fluency_tone=fluency_tone(fluency, step=not whole),
            moves='' if whole else format_step_moves(solve, step),
            case=case, page=page, remarks=remarks,
            lost=solve.transition_overheads.get(index, 0),
        ))

    return rows


def step_figures(row: StepRow, decimals: int) -> list[str]:
    """
    Spell the figures of a step.

    Args:
        row: The step.
        decimals: Those of its shares.

    Returns:
        One per column but the first, nothing for a step skipped.

    """
    if row.kind == 'skipped':
        return [''] * (len(COLUMNS) - 1)

    return [
        str(row.htm),
        format_duration(row.recognition),
        f'{ row.recognition_percent:.{ decimals }f}%',
        format_duration(row.execution),
        f'{ row.execution_percent:.{ decimals }f}%',
        format_duration(row.time),
        f'{ row.time_percent:.{ decimals }f}%',
        f'{ row.tps:.2f}',
        f'{ row.execution_tps:.2f}',
        f'{ row.fluency }%' if row.fluency else '',
    ]


def draw_moves(row: StepRow, theme: TerminalTheme) -> Text:
    """
    Write the moves of a step, then its case and the remarks.

    Returns:
        The text, empty when there is nothing to tell.

    """
    remarks = []
    if row.case:
        remarks.append(linked(theme, row.case, row.page, 'comment'))
    remarks.extend(
        paint(theme, (hold(remark), 'comment')) for remark in row.remarks
    )
    parts = [markup(theme, row.moves)] if row.moves else []
    if remarks:
        parts.append(paint(
            theme, (hold('// '), 'comment'), Text(' ').join(remarks),
        ))

    return Text(' ').join(parts)


def draw_row(row: StepRow, theme: TerminalTheme) -> list[Text]:
    """
    Draw the cells of a step.

    Returns:
        The cells, one per column.

    """
    pair = row.kind == 'substep'
    name = f'  { row.name.removeprefix("F2L ") }' if pair else row.name
    colours = (
        row.htm_tone, 'text', 'dim', 'text', 'dim', 'bold text',
        row.time_tone, 'tps', 'tps-e', row.fluency_tone,
    )

    return [
        paint(theme, (name, row.colour if pair else f'bold { row.colour }')),
        *(
            paint(theme, (text, colour) if text else (NOTHING, 'dim'))
            for text, colour in zip(
                step_figures(row, 1), colours, strict=True,
            )
        ),
    ]


def draw_steps(
        solve: Solve, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the steps to scale, then their figures and their moves.

    Args:
        solve: The solve, analysed.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    rows = step_rows(solve)
    lines = step_bar(
        theme,
        [
            Split(
                row.name, row.colour, row.recognition, row.execution,
                'F2L' if row.kind == 'substep' else '',
            )
            for row in rows if row.kind in {'step', 'substep'}
        ],
        width,
    )
    if lines:
        lines.append(Text())
    if solve.orientation_moves:
        lines.append(paint(
            theme, ('Orientation ', 'dim'),
            (str(solve.orientation_moves), 'bold rotation'),
            (f'  // { solve.orientation_faces }', 'comment'),
        ))

    indent = INDENT if width >= ROOMY_WIDTH else NARROW_INDENT
    cells: list[Sequence[Content] | Under] = []
    for row in rows:
        cells.append(draw_row(row, theme))
        under = draw_moves(row, theme)
        if row.kind == 'skipped':
            under = paint(theme, ('Skipped', 'skipped'))
        if under:
            cells.append(Under(under, indent))
        if row.lost:
            cells.append(Under(paint(theme, (
                f'↳ +{ row.lost } QTM lost in transition', 'trans-overhead',
            )), indent))

    # A share needs no title: it follows its time
    columns = [
        replace(column, title='') if column.title.endswith('%') else column
        for column in COLUMNS
    ]

    return [*lines, *table(theme, columns, cells, width)]


def draw_analysis(
        solve: Solve, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the reconstruction of the solve just done.

    Args:
        solve: The solve, analysed.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    return frame(
        theme,
        paint(
            theme, ('Analysis', 'bold text'),
            (f' { solve.method_analyser.name }', 'dim'),
        ),
        draw_steps(solve, theme, inner(width)),
        width,
    )


def plain_steps(solve: Solve) -> list[str]:
    """
    Write the steps of a solve for a file.

    Args:
        solve: The solve, analysed.

    Returns:
        The orientation, then a line a step.

    """
    lines = []
    if solve.orientation_moves:
        lines = [*plain_sheet([(
            'Orientation',
            f'{ solve.orientation_moves } // { solve.orientation_faces }',
        )]), '']

    *columns, fluency = COLUMNS
    rows = []
    for row in step_rows(solve):
        remarks = ' '.join([row.case, *row.remarks]).strip()
        moves = Text.from_markup(row.moves, emoji=False).plain
        if row.kind == 'skipped':
            moves = SKIPPED
        rows.append([
            row.name, *step_figures(row, 2),
            str(row.lost) if row.lost else '',
            f'{ moves } // { remarks }' if remarks else moves,
        ])

    return lines + plain_table(
        [
            *columns, replace(fluency, title='Fluency'),
            Column('Lost QTM', right=True), Column('Moves'),
        ],
        rows,
    )


def plain_analysis(solve: Solve) -> list[str]:
    """
    Write the reconstruction of the solve just done for a file.

    Args:
        solve: The solve, analysed.

    Returns:
        The lines.

    """
    return [
        plain_heading('analysis', solve.method_analyser.name),
        *plain_steps(solve),
    ]
