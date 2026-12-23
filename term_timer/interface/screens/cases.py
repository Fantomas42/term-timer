"""Screens of the cases: those met in the solves, those trained."""
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Final
from typing import NamedTuple
from typing import cast

from cubing_algs.cases import get_case
from rich.text import Text

from term_timer.annotations import CaseReport
from term_timer.annotations import CfopReport
from term_timer.constants import DNF
from term_timer.formatter import cube_name
from term_timer.formatter import format_duration
from term_timer.formatter import format_grade
from term_timer.formatter import format_term_timer_case_url
from term_timer.formatter import local_date
from term_timer.formatter import plural
from term_timer.interface.design.bricks.bar import FULL
from term_timer.interface.design.bricks.bar import RECOGNITION
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import linked
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_sheet
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme

# Width from which the recognition and the execution are drawn too
LARGE_WIDTH: Final = 120

# Columns of the longest of their bars
BAR: Final = 28

# What a cell without a value holds on a screen
NOTHING: Final = '—'

STEPS: Final = ('oll', 'pll')
SKIPPED: Final = 'SKIP'

# The least useful ones leave first, two of them together
CFOP_COLUMNS: Final = (
    Column('Case'), Column('Σ', right=True),
    Column('Freq.', right=True, rank=1), Column('Prob.', right=True, rank=4),
    Column('Reco', right=True), Column('Exec', right=True),
    Column('Time', right=True),
    Column('Ao5', right=True), Column('Ao12', right=True),
    Column('QTM', right=True, rank=3), Column('TPS', right=True, rank=2),
    Column('eTPS', right=True, rank=4),
)

CASE_COLUMNS: Final = (
    Column('Case'), Column('Name', rank=3), Column('Count', right=True, rank=1),
    Column('Last', rank=2), Column('Best', right=True),
    Column('Ao5', right=True), Column('Trend'), Column('Ao12', right=True),
    Column('State'), Column('Due'),
)
SECOND_NAME: Final = 1
TREND: Final = 6

# Columns only the cases with a card have
CARD: Final = 2

STATE_COLUMNS: Final = (
    Column('State'), Column('Cases', right=True),
    Column('Overdue', right=True), Column('Best', right=True),
    Column('Mean', right=True), Column('Worst', right=True),
)

TRENDS: Final = {'up': '↗', 'flat': '→', 'down': '↘'}


class CfopView(NamedTuple):
    """What was asked of the cases met: which ones, in which order."""

    note: str
    cube_size: int = 3
    steps: Sequence[str] = STEPS
    sort: str = 'count'
    order: str = 'asc'


class CaseRow(NamedTuple):
    """How a case trained stands, its times in nanoseconds, 0 for a DNF."""

    name: str
    second_name: str = ''
    page: str = ''
    attempts: int = 0
    # Epoch seconds, 0 for a case never trained
    last: int = 0
    best: int | None = None
    ao5: int | None = None
    trend: str = ''
    ao12: int | None = None
    state: str = 'New'
    due: datetime | None = None
    overdue: bool = False


class StateRow(NamedTuple):
    """The cases whose cards share a state, and the best time of each."""

    label: str
    cases: int
    overdue: int
    bests: Sequence[int]


class CasesReport(NamedTuple):
    """How the cases of a step stand, without states when it has no card."""

    label: str
    cases: Sequence[CaseRow]
    states: Sequence[StateRow]


def figure(value: int | None) -> str:
    """
    Spell a time.

    Args:
        value: Nanoseconds, 0 for a DNF, None when there is none.

    Returns:
        The time in seconds, nothing when there is none.

    """
    if value is None:
        return ''

    return format_duration(value) if value else DNF


def draw_figure(
        theme: TerminalTheme, value: int | None, colour: str,
) -> Text:
    """
    Draw a time.

    Returns:
        The time in its colour, a dash when there is none.

    """
    if value is None:
        return paint(theme, (NOTHING, 'dim'))

    return paint(theme, (figure(value), colour if value else 'dnf'))


# The cases met in the solves


def sort_cases(
        reports: Sequence[CaseReport], view: CfopView,
) -> list[CaseReport]:
    """
    Put cases in the order asked for.

    Returns:
        The cases, those without the figure looked at being the lowest.

    """
    def key(report: CaseReport) -> tuple[float, str]:
        if view.sort == 'case':
            return 0, report['case']

        value = cast('float | None', report[view.sort])  # type: ignore[literal-required]
        return -1 if value is None else value, report['case']

    return sorted(reports, key=key, reverse=view.order == 'desc')


def case_figures(report: CaseReport) -> list[str]:
    """
    Spell the figures of a case.

    Returns:
        One per column but the first, nothing for a figure that is zero:
        a skip has no time, a rare case no average.

    """
    figures = [
        *(
            (time, format_duration(int(time))) for time in (
                report['recognition'], report['execution'], report['time'],
                report['ao5'] or 0, report['ao12'] or 0,
            )
        ),
        *(
            (value, f'{ value:.2f}')
            for value in (report['qtm'], report['tps'], report['etps'])
        ),
    ]

    return [
        str(report['count']),
        f'{ report["frequency"] * 100:.2f}%',
        f'{ report["probability"] * 100:.2f}%',
        *(text if value else '' for value, text in figures),
    ]


def draw_case(
        step: str, report: CaseReport, theme: TerminalTheme,
) -> list[Text]:
    """
    Draw the cells of a case met.

    Returns:
        The cells, one per column.

    """
    if report['case'] == SKIPPED:
        head = paint(theme, ('Skipped', 'skipped'))
    else:
        case = get_case(step, report['case'])
        head = linked(theme, case.name, format_term_timer_case_url(case))

    often = report['frequency'] > report['probability']
    colours = (
        'text', 'good' if often else 'bad', 'dim', 'text', 'text',
        'bold text', 'ao5', 'ao12', 'qtm', 'tps', 'tps-e',
    )

    return [
        head,
        *(
            paint(theme, (text, colour) if text else (NOTHING, 'dim'))
            for text, colour in zip(
                case_figures(report), colours, strict=True,
            )
        ),
    ]


def draw_times(
        step: str, report: CaseReport, longest: float, theme: TerminalTheme,
) -> Text:
    """
    Draw the recognition then the execution of a case, to scale.

    Args:
        step: Its step.
        report: The case.
        longest: Time of the slowest case of the step.
        theme: The theme to take the colours from.

    Returns:
        The bar, nothing for a case skipped without a turn.

    """
    if not report['time']:
        return Text()

    looked = round(report['recognition'] / longest * BAR)
    turned = max(1, round(report['execution'] / longest * BAR))

    return paint(
        theme, (RECOGNITION * looked + FULL * turned, f'step-{ step }'),
    )


def steps_met(report: CfopReport, view: CfopView) -> list[str]:
    """
    Tell which steps can be shown.

    Returns:
        The steps asked for that have a case.

    """
    return [step for step in view.steps if report['cases'].get(step)]


def nothing_met(view: CfopView) -> str:
    """
    Say that the solves have no case.

    Returns:
        The sentence.

    """
    return (
        f'No analysed solve for { cube_name(view.cube_size) } '
        f'in { view.note }.'
    )


def draw_cfop(
        report: CfopReport, view: CfopView, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the last layer cases met, a frame a step.

    Args:
        report: Statistics of the cases, by step, one having some.
        view: What was asked.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    large = width >= LARGE_WIDTH
    columns = list(CFOP_COLUMNS)
    if large:
        columns.append(Column(f'{ RECOGNITION } reco { FULL } exec'))
    arrow = '↓' if view.order == 'desc' else '↑'
    mean = report['mean']
    grade = format_grade(mean)

    lines: list[Text] = []
    steps = steps_met(report, view)
    for step in steps:
        cases = report['cases'][step]
        longest = max(case['time'] for case in cases)
        rows = [
            [
                *draw_case(step, case, theme),
                *([draw_times(step, case, longest, theme)] if large else []),
            ]
            for case in sort_cases(cases, view)
        ]
        met = sum(case['case'] != SKIPPED for case in cases)
        lines.extend(frame(
            theme,
            paint(
                theme, (step.upper(), 'bold text'),
                (f' { plural(met, "case") }', 'dim'),
            ),
            table(theme, columns, rows, inner(width)),
            width,
            state=paint(theme, (f'sorted by { view.sort } { arrow }', 'dim')),
            foot=paint(
                theme, (hold('Grade CFOP '), 'dim'),
                (grade, f'bold grade_{ grade.lower() }'),
                (hold(f' { mean:.2f}'), 'text'),
                (f' · { cube_name(view.cube_size) } · { view.note }', 'dim'),
            ) if step == steps[-1] else '',
            colour='accent' if step == steps[0] else 'line',
            dot=f'step-{ step }',
        ))

    return lines


def plain_cfop(report: CfopReport, view: CfopView) -> list[str]:
    """
    Write the last layer cases met for a file, in a single table.

    Args:
        report: Statistics of the cases, by step.
        view: What was asked.

    Returns:
        A line a case under the titles, then the grade.

    """
    step_column, *figures = CFOP_COLUMNS
    mean = report['mean']

    return [
        plain_heading(
            'cfop', cube_name(view.cube_size), view.note,
            f'sorted by { view.sort } { view.order }',
        ),
        *plain_table(
            [
                replace(step_column, title='Step'), step_column,
                replace(figures[0], title='Count'), *figures[1:],
            ],
            [
                [step.upper(), case['case'], *case_figures(case)]
                for step in steps_met(report, view)
                for case in sort_cases(report['cases'][step], view)
            ],
        ),
        '',
        *plain_sheet([('Grade CFOP', f'{ format_grade(mean) } { mean:.2f}')]),
    ]


# The cases trained


def card_due(row: CaseRow) -> str:
    """
    Tell when a card comes back.

    Returns:
        A day, or that it is passed, nothing without a card.

    """
    if row.due is None:
        return ''

    return 'Overdue' if row.overdue else f'{ row.due.astimezone():%Y-%m-%d}'


def state_figures(row: StateRow) -> list[int | None]:
    """
    Sum the best times of the cases in a state.

    Returns:
        The best, the mean and the worst, None when none was trained.

    """
    if not row.bests:
        return [None] * 3

    return [
        min(row.bests), round(sum(row.bests) / len(row.bests)),
        max(row.bests),
    ]


def with_total(states: Sequence[StateRow]) -> list[StateRow]:
    """
    Add the row of all the cases.

    Returns:
        The states, then their total.

    """
    return [
        *states,
        StateRow(
            'Total',
            sum(row.cases for row in states),
            sum(row.overdue for row in states),
            [best for row in states for best in row.bests],
        ),
    ]


def draw_states(
        report: CasesReport, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the recap of the cards.

    Returns:
        The lines, none wider than asked.

    """
    rows = []
    for row in with_total(report.states):
        best, mean, worst = state_figures(row)
        known = row.label.lower() in theme
        rows.append([
            paint(theme, (
                row.label, f'bold { row.label.lower() if known else "text" }',
            )),
            paint(theme, (str(row.cases), 'text')),
            paint(theme, (str(row.overdue), 'bold bad' if row.overdue
                          else 'dim')),
            draw_figure(theme, best, 'best'),
            draw_figure(theme, mean, 'ao5'),
            draw_figure(theme, worst, 'cold'),
        ])

    return frame(
        theme,
        paint(theme, (report.label, 'bold text'), (' cards', 'dim')),
        table(theme, STATE_COLUMNS, rows, inner(width)),
        width,
        colour='accent',
    )


def draw_trained(row: CaseRow, theme: TerminalTheme) -> list[Text]:
    """
    Draw the cells of a case trained.

    Returns:
        The cells, one per column.

    """
    due = card_due(row)

    return [
        linked(theme, row.name, row.page) if row.page
        else paint(theme, (row.name, 'text')),
        paint(theme, (row.second_name, 'dim')),
        paint(theme, (
            str(row.attempts), 'text' if row.attempts else 'dim',
        )),
        paint(theme, (
            local_date(row.last)[:10] if row.last else NOTHING, 'dim',
        )),
        draw_figure(theme, row.best, 'best'),
        draw_figure(theme, row.ao5, 'ao5'),
        paint(theme, (TRENDS[row.trend], f'trend-{ row.trend }'))
        if row.trend else Text(),
        draw_figure(theme, row.ao12, 'ao12'),
        paint(theme, (row.state, f'bold { row.state.lower() }')),
        paint(theme, (
            due or NOTHING,
            'bold bad' if row.overdue else 'text' if due else 'dim',
        )),
    ]


def draw_cases(
        report: CasesReport,
        restrictions: Sequence[str],
        theme: TerminalTheme,
        width: int,
) -> list[Text]:
    """
    Draw how the cases of a step stand, their cards first.

    Args:
        report: The cases.
        restrictions: What they were restricted to.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    columns = list(CASE_COLUMNS)
    # An arrow needs no title
    columns[TREND] = Column('')
    # A second name is folded between its words only
    columns[SECOND_NAME] = replace(columns[SECOND_NAME], fold=max(
        (len(word) for row in report.cases
         for word in row.second_name.split()),
        default=0,
    ))
    rows = [draw_trained(row, theme) for row in report.cases]
    kept = range(len(columns) - (0 if report.states else CARD))
    found = [
        index for index in kept
        if index not in {SECOND_NAME, TREND} or any(row[index] for row in rows)
    ]

    foot = [paint(theme, (hold(plural(len(rows), 'case')), 'text'))]
    foot.extend(paint(theme, (hold(one), 'accent')) for one in restrictions)

    return [
        *(draw_states(report, theme, width) if report.states else ()),
        *frame(
            theme,
            paint(theme, (report.label, 'bold text'), (' cases', 'dim')),
            table(
                theme, [columns[index] for index in found],
                [[row[index] for index in found] for row in rows],
                inner(width),
            ),
            width,
            foot=paint(theme, (' · ', 'dim')).join(foot),
            colour='line' if report.states else 'accent',
        ),
    ]


def plain_cases(
        report: CasesReport, restrictions: Sequence[str],
) -> list[str]:
    """
    Write how the cases of a step stand for a file.

    Args:
        report: The cases.
        restrictions: What they were restricted to.

    Returns:
        The table of the cards, then the one of the cases.

    """
    lines = [plain_heading(
        'train', report.label, plural(len(report.cases), 'case'),
        *restrictions,
    )]
    if report.states:
        lines += plain_table(STATE_COLUMNS, [
            [
                row.label, str(row.cases), str(row.overdue),
                *map(figure, state_figures(row)),
            ]
            for row in with_total(report.states)
        ])
        lines.append('')

    count = len(CASE_COLUMNS) - (0 if report.states else CARD)
    lines += plain_table(CASE_COLUMNS[:count], [
        [
            row.name, row.second_name, str(row.attempts),
            local_date(row.last)[:10] if row.last else '',
            figure(row.best), figure(row.ao5), row.trend, figure(row.ao12),
            row.state, card_due(row),
        ][:count]
        for row in report.cases
    ])

    return lines
