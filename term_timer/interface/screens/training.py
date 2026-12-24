"""A training: its session, its cases and cards, its attempts, its summary."""
from collections.abc import Sequence
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.constants import DNF
from term_timer.formatter import format_duration
from term_timer.formatter import plural
from term_timer.fsrs.rating import BAND_AGAIN
from term_timer.fsrs.rating import BAND_EASY
from term_timer.fsrs.rating import BAND_GOOD
from term_timer.fsrs.rating import HIGH_STABILITY_FLOOR_DAYS
from term_timer.fsrs.rating import MISSED_WEIGHT
from term_timer.fsrs.rating import PAUSE_TOLERANCE
from term_timer.fsrs.rating import PAUSE_WEIGHT
from term_timer.fsrs.rating import TIME_SCALE
from term_timer.fsrs.rating import TPS_SCALE
from term_timer.fsrs.rating import RatingBreakdown
from term_timer.interface.design.bricks.beside import beside
from term_timer.interface.design.bricks.frame import compact
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.frame import section
from term_timer.interface.design.bricks.row import row
from term_timer.interface.design.bricks.scale import Band
from term_timer.interface.design.bricks.scale import scale
from term_timer.interface.design.bricks.sheet import sheet
from term_timer.interface.design.bricks.table import Column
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
from term_timer.interface.screens.cases import NOTHING
from term_timer.interface.screens.cases import draw_figure
from term_timer.interface.screens.cases import figure
from term_timer.interface.screens.result import Parts
from term_timer.interface.screens.result import Result
from term_timer.interface.screens.result import averages
from term_timer.interface.screens.result import clock
from term_timer.interface.screens.result import draw_rows
from term_timer.interface.screens.result import duration
from term_timer.interface.screens.result import gap
from term_timer.interface.screens.result import record_rows
from term_timer.interface.screens.result import result_pairs
from term_timer.interface.screens.result import spell
from term_timer.interface.screens.result import standing

# Columns between the cube of a case and its card, and those the card needs
# to be next to it
CUBE_GAP: Final = 4
NARROWEST_CARD: Final = 34

# What the sign of a trend is called in a file
SIGNS: Final = str.maketrans({'↗': 'up', '→': 'flat', '↘': 'down'})

RATINGS: Final = ('Again', 'Hard', 'Good', 'Easy')

# The bands of the scores, the last one having no end in fact
BANDS: Final = (
    Band('Easy', 'easy', BAND_EASY), Band('Good', 'good', BAND_GOOD),
    Band('Hard', 'hard', BAND_AGAIN), Band('Again', 'again', 2.),
)

BREAKDOWN_COLUMNS: Final = (
    Column('Criterion'), Column('Value', right=True), Column('Reference'),
    Column('Penalty'),
)

SUMMARY_COLUMNS: Final = (
    Column('Case'), Column('Name', rank=1), Column('Count', right=True),
    Column('Mean', right=True), Column('Best', right=True),
    Column('State'), Column('Due'),
)


class Session(NamedTuple):
    """
    What is trained.

    Attributes:
        label: Name of the step.
        facts: Labels and values: its cases, how they are chosen.
        free_play: Whether nothing is written.

    """

    label: str
    facts: Sequence[tuple[str, str]]
    free_play: bool = False


class CardView(NamedTuple):
    """
    The card of a case, a new one by default.

    Attributes:
        state: What it is called.
        step: Where it stands in its learning, as 1/2.
        due: When it comes back.
        urgency: Name of the colour of that date.
        stability: Days, None when unknown.
        difficulty: From 1 to 10, None when unknown.

    """

    state: str = 'New'
    step: str = ''
    due: str = ''
    urgency: str = 'text'
    stability: float | None = None
    difficulty: float | None = None


class CaseView(NamedTuple):
    """
    A case to train, as it stands before the attempt.

    Attributes:
        name: What it is called.
        second_name: Its other name.
        page: Address of its page.
        attempt: Rank of the attempt among all those of the case.
        card: Its card, None when nothing is rated.
        focus: What the session is about, when it changes.
        best: Best time in nanoseconds, None when there is none.
        ao5: Current average, 0 for a DNF, None when there is none.
        ao12: Likewise.
        trend: How it goes, and the name of the colour of that.
        rotation: How to hold the cube first.
        solution: Its solution with the tags of the theme, if it is given.
        solution_page: Address playing it.

    """

    name: str
    second_name: str = ''
    page: str = ''
    attempt: int = 1
    card: CardView | None = None
    focus: str = ''
    best: int | None = None
    ao5: int | None = None
    ao12: int | None = None
    trend: tuple[str, str] = ('', 'text')
    rotation: str = ''
    solution: str = ''
    solution_page: str = ''


class Rated(NamedTuple):
    """
    A rating, and what it makes of a card.

    Attributes:
        name: The rating.
        former: The card before it.
        latter: The card after it.
        breakdown: Where it comes from, None to leave it out.
        applied: Whether it is given, or only suggested.

    """

    name: str
    former: CardView
    latter: CardView
    breakdown: RatingBreakdown | None = None
    applied: bool = True


class Trained(NamedTuple):
    """
    An attempt on a case.

    Attributes:
        result: Its time, its averages and its records.
        trend: How the case goes, and the name of the colour of that.
        moves: Name of each step, empty for a lone one, and its moves with
            the tags of the theme.
        rated: The rating it deserves, None when nobody knows it.
        question: Why the solver has to rate it, empty when they do not.

    """

    result: Result
    trend: tuple[str, str] = ('', 'text')
    moves: Sequence[tuple[str, str]] = ()
    rated: Rated | None = None
    question: str = ''


class CaseSummary(NamedTuple):
    """What was done of a case, its times in nanoseconds."""

    name: str
    second_name: str
    page: str
    attempts: int
    mean: int
    best: int
    card: CardView | None


class Summary(NamedTuple):
    """
    What a session was worth, its times in nanoseconds.

    Attributes:
        label: Name of the step.
        attempts: Their number, failures aside.
        time: All their times.
        mean: The mean of them.
        best: The best of them.
        worst: The worst of them.
        cases: What was done of each case.
        updated: How many cards were reviewed.

    """

    label: str
    attempts: int
    time: int
    mean: int
    best: int
    worst: int
    cases: Sequence[CaseSummary]
    updated: int = 0


def coloured(name: str) -> str:
    """
    Name the colour of a state or of a rating.

    Args:
        name: The state or the rating.

    Returns:
        A name of the theme, its attribute before it.

    """
    return f'bold { name.lower() }'


# The session


def draw_session(
        view: Session, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw what is trained.

    Args:
        view: The session.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    return frame(
        theme,
        paint(theme, ('Training', 'bold text'), (f' { view.label }', 'dim')),
        sheet(
            theme,
            [
                (label, paint(theme, (value, 'text')))
                for label, value in view.facts
            ],
            inner(width),
        ),
        width, dot='trainer',
        state=paint(
            theme, ('free play, nothing is saved', 'caution'),
        ) if view.free_play else '',
    )


def plain_session(view: Session) -> list[str]:
    """
    Write what is trained for a file.

    Args:
        view: The session.

    Returns:
        A line a fact.

    """
    return [
        plain_heading(
            'train', view.label, *(['free play'] if view.free_play else []),
        ),
        *plain_sheet(view.facts),
    ]


# The case


def case_facts(view: CaseView) -> list[tuple[str, Parts]]:
    """
    Tell how a case stands.

    Args:
        view: The case.

    Returns:
        Each label and its value, what is unknown being left out.

    """
    facts: list[tuple[str, Parts]] = []
    if card := view.card:
        state: Parts = [(card.state, coloured(card.state))]
        if card.step:
            state.append((f' { card.step }', 'dim'))
        if card.state == 'New':
            state.append((' to evaluate', 'dim'))
        facts.append(('State', state))
        if card.due:
            facts.append(('Due', [(card.due, card.urgency)]))
        if card.stability is not None:
            facts.append((
                'Stability', [(f'{ card.stability:.1f} days', 'text')],
            ))
        if card.difficulty is not None:
            facts.append(('Difficulty', [(f'{ card.difficulty:.1f}', 'text')]))

    facts.append(('Attempt', [(f'#{ view.attempt }', 'text')]))
    for label, value, colour in (
            ('Best', view.best, 'best'), ('Ao5', view.ao5, 'ao5'),
            ('Ao12', view.ao12, 'ao12'),
    ):
        if value is None:
            continue
        parts = [(figure(value), colour if value else 'dnf')]
        if label == 'Ao5' and view.trend[0]:
            parts.append((f' { view.trend[0] }', view.trend[1]))
        facts.append((label, parts))

    return facts


def draw_title(theme: TerminalTheme, title: str, view: CaseView) -> Text:
    """
    Name the attempt, its case leading to its page.

    Args:
        theme: The theme to take the colours from.
        title: What the attempt is called.
        view: The case.

    Returns:
        The text.

    """
    return paint(
        theme,
        linked(theme, title, view.page, 'bold link') if view.page
        else (title, 'bold text'),
        (f'  { view.second_name }' if view.second_name else '', 'dim'),
    )


def draw_case(
        view: CaseView,
        picture: Sequence[Text],
        theme: TerminalTheme,
        width: int,
) -> list[Text]:
    """
    Draw a case: its cube, its card, its solution if it is given.

    Args:
        view: The case.
        picture: The lines of its cube, none to leave it out.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    room = width
    if picture:
        left = width - CUBE_GAP - max(line.cell_len for line in picture)
        if left >= NARROWEST_CARD:
            room = left

    facts = sheet(
        theme,
        [
            (label, paint(theme, *((hold(text), tone) for text, tone in parts)))
            for label, parts in case_facts(view)
        ],
        room, 2,
    )
    lines = row(
        theme, 'Focus', paint(theme, (view.focus, 'text')), width,
        'fsrs-focus',
    ) if view.focus else []
    lines += [*beside([picture, facts], width, CUBE_GAP), Text()]

    if view.solution:
        parts: list[Content | tuple[str, str]] = []
        if view.rotation:
            parts.append((f'{ view.rotation } ', 'bold rotation'))
        parts.append(
            markup(theme, f'[bold text]{ view.solution }[/bold text]'),
        )
        if view.solution_page:
            parts += [
                '  ', linked(theme, 'View', view.solution_page),
                (hold(' ↗'), 'dim'),
            ]
        lines += row(
            theme, 'Solution', paint(theme, *parts), width, 'solution',
        )

    return lines


def plain_case(view: CaseView) -> list[tuple[str, str]]:
    """
    Tell a case for a file.

    Args:
        view: The case.

    Returns:
        Each label and its value.

    """
    pairs = [
        ('Name', view.second_name), ('Page', view.page),
        ('Focus', view.focus),
        *(
            (label, spell(parts).translate(SIGNS))
            for label, parts in case_facts(view)
        ),
    ]
    if view.solution:
        moves = Text.from_markup(view.solution, emoji=False).plain
        pairs += [
            ('Solution', f'{ view.rotation } { moves }'.strip()),
            ('Player', view.solution_page),
        ]

    return [(label, value) for label, value in pairs if value]


# The attempt


def moved(former: float | None, latter: float, *, good: bool) -> Parts:
    """
    Tell how much a figure of a card moves.

    Args:
        former: The figure before.
        latter: The figure after.
        good: Whether it is better to have more of it.

    Returns:
        The gap, none when it cannot be seen.

    """
    if former is None:
        return []
    delta = latter - former
    if not round(delta, 1):
        return []

    return [(
        f' { delta:+.1f}', 'good' if (delta > 0) == good else 'bad',
    )]


def card_change(rated: Rated) -> list[Parts]:
    """
    Tell what a rating makes of a card.

    Args:
        rated: The rating.

    Returns:
        The change of its state if there is one, and when it comes back.

    """
    former, latter = rated.former, rated.latter
    found: list[Parts] = []
    if former.state != latter.state:
        found.append([
            (former.state, coloured(former.state)), (' → ', 'dim'),
            (latter.state, coloured(latter.state)),
        ])
    found.append([(f'review { latter.due }', latter.urgency)])

    return found


def card_figures(rated: Rated) -> list[Parts]:
    """
    Tell what a rating makes of the figures of a card.

    Args:
        rated: The rating.

    Returns:
        Its stability and its difficulty, with how much they move.

    """
    former, latter = rated.former, rated.latter
    found: list[Parts] = []
    if latter.stability is not None:
        found.append([
            ('stability ', 'dim'), (f'{ latter.stability:.1f} days', 'text'),
            *moved(former.stability, latter.stability, good=True),
        ])
    if latter.difficulty is not None:
        found.append([
            ('difficulty ', 'dim'), (f'{ latter.difficulty:.1f}', 'text'),
            *moved(former.difficulty, latter.difficulty, good=False),
        ])

    return found


def rated_message(rated: Rated) -> str:
    """
    Say which rating an attempt was given.

    Args:
        rated: The rating.

    Returns:
        The words after the name of the attempt, with the tags of the theme.

    """
    return ' · '.join(
        ''.join(
            f'[{ tone }]{ text }[/{ tone }]' for text, tone in parts
        )
        for parts in (
            [('rated ', 'text'), (rated.name, coloured(rated.name))],
            *card_change(rated), *card_figures(rated),
        )
    )


def trained_rows(
        view: Trained, theme: TerminalTheme,
) -> list[tuple[str, str, list[Parts]]]:
    """
    Tell the time of an attempt, its averages and its records.

    Args:
        view: The attempt.
        theme: The theme, which does not have a colour for every average.

    Returns:
        The label of each line, its colour and its values.

    """
    result = view.result
    first = [duration(result)]
    if result.delta:
        first.append([gap(result.delta)])
    first += averages(result, theme)
    if view.trend[0]:
        first.append([view.trend])

    return [('Duration', 'duration', first), *record_rows(result)]


def rating_rows(view: Trained) -> list[tuple[str, str, list[Parts]]]:
    """
    Tell the rating of an attempt, and the question left to the solver.

    Args:
        view: The attempt.

    Returns:
        The label of each line, its colour and its values.

    """
    rows: list[tuple[str, str, list[Parts]]] = []
    if rated := view.rated:
        rows.append((
            'Rating' if rated.applied else 'Suggested', 'fsrs-result',
            [[(rated.name, coloured(rated.name))], *card_change(rated)],
        ))
        if figures := card_figures(rated):
            rows.append(('Card', 'fsrs-result', figures))
    if view.question:
        rows += [
            ('Rating', 'fsrs-result', [[(view.question, 'caution')]]),
            ('', 'fsrs-result', [
                [(f'{ rank } { name }', coloured(name))]
                for rank, name in enumerate(RATINGS, 1)
            ]),
        ]

    return rows


def verdict(view: Trained) -> tuple[str, str]:
    """
    Tell the one thing to know of an attempt.

    Args:
        view: The attempt.

    Returns:
        A few words and the name of their colour.

    """
    if view.result.flag == DNF:
        return DNF, 'bad'
    if view.question:
        return 'to rate', 'caution'
    if view.rated:
        return view.rated.name, view.rated.name.lower()

    return standing(view.result)


def penalty(value: float) -> tuple[str, str]:
    """
    Spell what a criterion adds to a score.

    Args:
        value: The penalty, 0 being the best.

    Returns:
        The penalty, signed, and the name of its colour.

    """
    return f'{ round(value, 2) + 0.:+.2f}', 'caution' if value > 0 else 'good'


def criteria(
        breakdown: RatingBreakdown,
) -> list[tuple[str, str, str, tuple[str, str]]]:
    """
    Tell where a rating comes from.

    Args:
        breakdown: The rating, in detail.

    Returns:
        Each criterion, its value, what it is compared to and what it costs.

    """
    return [
        (
            'TPS', f'{ breakdown.tps:.2f}',
            f'ref { breakdown.tps_ref }, /{ TPS_SCALE }',
            penalty(breakdown.tps_pen),
        ),
        (
            'Pauses', str(breakdown.pauses),
            f'free { PAUSE_TOLERANCE }, x{ PAUSE_WEIGHT }',
            penalty(breakdown.pause_pen),
        ),
        (
            'Missed', str(breakdown.missed_qtm), f'x{ MISSED_WEIGHT }',
            penalty(breakdown.missed_pen),
        ),
        (
            'Time', f'{ breakdown.time_s:.2f}s',
            f'soft { breakdown.time_soft }s, /{ TIME_SCALE }',
            penalty(breakdown.time_pen),
        ),
        (
            'QTM', str(breakdown.executed_qtm),
            f'solution { breakdown.reference_qtm }',
            ('over solution → Again', 'again') if breakdown.forced
            else ('within solution', 'good'),
        ),
        ('Score', f'{ breakdown.score:.2f}', '', ('', 'text')),
    ]


def floor_note(breakdown: RatingBreakdown) -> str:
    """
    Say that a failure was softened.

    Args:
        breakdown: The rating, in detail.

    Returns:
        The sentence, empty when it was not.

    """
    if not breakdown.floored:
        return ''

    return (
        'Floored Again → Hard: clean, and a stability of '
        f'{ HIGH_STABILITY_FLOOR_DAYS:.0f} days or more.'
    )


def draw_breakdown(
        theme: TerminalTheme, breakdown: RatingBreakdown, width: int,
) -> list[Text]:
    """
    Draw where a rating comes from.

    Args:
        theme: The theme to take the colours from.
        breakdown: The rating, in detail.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    columns = [Column(''), *BREAKDOWN_COLUMNS[1:]]
    lines = [
        Text(),
        *section(theme, 'How it was rated', width),
        *table(
            theme, columns,
            [
                [
                    paint(theme, (label, 'text')),
                    paint(theme, (value, 'bold text')),
                    paint(theme, (reference, 'dim')), paint(theme, cost),
                ]
                for label, value, reference, cost in criteria(breakdown)
            ],
            width,
        ),
        *scale(theme, breakdown.score, BANDS, width),
    ]
    if note := floor_note(breakdown):
        lines.append(paint(theme, (note, 'hard')))

    return lines


def draw_trained(
        view: Trained, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw what an attempt on a case is worth.

    Args:
        view: The attempt.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    room = inner(width)
    figures = view.result.figures

    body = draw_rows(theme, trained_rows(view, theme), room)
    if figures:
        body += draw_rows(theme, [(
            'Executed', 'analysis',
            [[measure] for measure in figures.measures],
        )], room)
    for name, moves in view.moves:
        body += row(
            theme, name, markup(theme, f'[text]{ moves }[/text]'), room,
            'step',
        )
    body += draw_rows(theme, rating_rows(view), room)
    if view.rated and view.rated.breakdown:
        body += draw_breakdown(theme, view.rated.breakdown, room)

    state, colour = verdict(view)

    return frame(
        theme, paint(theme, (view.result.title, 'bold text')), body, width,
        state=paint(theme, (state, f'bold { colour }')), colour=colour,
        dot='' if state else 'good',
    )


def plain_trained(view: Trained) -> list[str]:
    """
    Write what an attempt on a case is worth for a file.

    Args:
        view: The attempt.

    Returns:
        A line a value, then where its rating comes from.

    """
    pairs = result_pairs(view.result._replace(figures=None))
    if view.trend[0]:
        pairs.append(('Trend', view.trend[0].translate(SIGNS)))
    if view.result.figures:
        pairs.append(('Executed', ', '.join(
            text for text, _ in view.result.figures.measures
        )))
    pairs += [
        (name or 'Moves', Text.from_markup(moves, emoji=False).plain)
        for name, moves in view.moves
    ]
    pairs += [
        (label or 'Keys', ', '.join(map(spell, items)))
        for label, _, items in rating_rows(view)
    ]
    lines = [
        plain_heading(view.result.title, 'result'), *plain_sheet(pairs),
    ]
    if view.rated and view.rated.breakdown:
        breakdown = view.rated.breakdown
        lines += [
            '',
            *plain_table(BREAKDOWN_COLUMNS, [
                [label, value, reference, cost[0]]
                for label, value, reference, cost in criteria(breakdown)
            ]),
            *filter(None, [floor_note(breakdown)]),
        ]

    return lines


# The end


def summary_facts(view: Summary) -> list[tuple[str, str, str]]:
    """
    Tell the figures of a session.

    Args:
        view: The session.

    Returns:
        Each label, its value and the name of its colour.

    """
    return [
        ('Count', str(view.attempts), 'bold text'),
        ('Cases', str(len(view.cases)), 'text'),
        ('Time', clock(view.time), 'text'),
        ('Mean', clock(view.mean), 'text'),
        ('Best', clock(view.best), 'best'),
        ('Worst', clock(view.worst), 'bad'),
    ]


def draw_summary(
        view: Summary, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw what a session was worth, a case a line when it has several.

    Args:
        view: The session.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    room = inner(width)
    body = sheet(
        theme,
        [
            (label, paint(theme, (value, colour)))
            for label, value, colour in summary_facts(view)
        ],
        room,
    )
    if len(view.cases) > 1:
        rows: list[list[Content]] = []
        for case in view.cases:
            card = case.card or CardView()
            rows.append([
                linked(theme, case.name, case.page) if case.page
                else paint(theme, (case.name, 'text')),
                paint(theme, (case.second_name, 'dim')),
                paint(theme, (str(case.attempts), 'text')),
                draw_figure(theme, case.mean, 'text'),
                draw_figure(theme, case.best, 'best'),
                paint(theme, (card.state, coloured(card.state))),
                paint(theme, (
                    card.due or NOTHING, card.urgency if card.due else 'dim',
                )),
            ])
        body += [Text(), *table(theme, SUMMARY_COLUMNS, rows, room)]

    return frame(
        theme,
        paint(
            theme, ('Training summary', 'bold text'),
            (f' { view.label }', 'dim'),
        ),
        body, width, colour='accent',
        foot=paint(theme, (
            f'{ plural(view.updated, "card") } updated', 'dim',
        )) if view.updated else '',
    )


def plain_summary(view: Summary) -> list[str]:
    """
    Write what a session was worth for a file.

    Args:
        view: The session.

    Returns:
        Its figures, then a line a case.

    """
    pairs = [(label, value) for label, value, _ in summary_facts(view)]
    if view.updated:
        pairs.append(('Cards updated', str(view.updated)))
    lines = [plain_heading('train', view.label, 'summary'), *plain_sheet(pairs)]
    if len(view.cases) > 1:
        lines += ['', *plain_table(SUMMARY_COLUMNS, [
            [
                case.name, case.second_name, str(case.attempts),
                format_duration(case.mean), format_duration(case.best),
                (case.card or CardView()).state,
                case.card.due if case.card else '',
            ]
            for case in view.cases
        ])]

    return lines
