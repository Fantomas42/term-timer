"""What is read of a training, for its screens to draw it."""
import math
from datetime import UTC
from datetime import datetime
from typing import TYPE_CHECKING
from typing import Any
from typing import Final

from cubing_algs.algorithm import Algorithm
from cubing_algs.cases import get_case
from cubing_algs.cases import get_collection
from cubing_algs.cases.case import Case
from fsrs import State

from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.engine.training import METHOD
from term_timer.engine.training import STEP_CONFIGS
from term_timer.formatter import fluency_tone
from term_timer.formatter import format_alg_aufs
from term_timer.formatter import format_alg_cubing_url
from term_timer.formatter import format_alg_moves
from term_timer.formatter import format_alg_triggers
from term_timer.formatter import format_step_moves
from term_timer.formatter import format_term_timer_case_url
from term_timer.formatter import fsrs_state_label
from term_timer.formatter import plural
from term_timer.fsrs.scheduler import LEARNING_STEPS
from term_timer.fsrs.scheduler import RELEARNING_STEPS
from term_timer.fsrs.storage import Trainings
from term_timer.interface.screens.cases import TRENDS
from term_timer.interface.screens.cases import CaseRow
from term_timer.interface.screens.cases import CasesReport
from term_timer.interface.screens.cases import StateRow
from term_timer.interface.screens.training import CardView
from term_timer.interface.screens.training import CaseSummary
from term_timer.interface.screens.training import CaseView
from term_timer.interface.screens.training import Session
from term_timer.interface.screens.training import Summary
from term_timer.methods.annotations import StepSummary
from term_timer.methods.base import trim_aufs
from term_timer.solve import Solve
from term_timer.stats import Statistics
from term_timer.triggers import DEFAULT_TRIGGERS

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fsrs import Card

# Seconds
MINUTE: Final = 60


def find_case(step: str, code: str) -> Case:
    """
    Find a case the daemon names.

    Args:
        step: The step trained.
        code: Code of the case.

    Returns:
        The case.

    """
    training_case = STEP_CONFIGS[step].training_case
    if training_case is not None:
        return training_case.case

    return next(
        case for case in get_collection(f'{ METHOD }/{ step }').cases.values()
        if case.code == code
    )


def speed_trend(trend: str, peak_ratio: float | None) -> tuple[str, str]:
    """
    Tell how the speed of a case goes, against its best level.

    Compares the current Ao5 to the best Ao12 ever achieved: at or
    near the peak the case is progressing or holding its best level,
    well above it the muscle memory is degrading. Display only,
    never feeds the FSRS rating or scheduling.

    Args:
        trend: ``up``, ``flat``, ``down``, or nothing when too few
            timings are available.
        peak_ratio: Ratio of the current Ao5 over the best Ao12.

    Returns:
        The sign, how much is lost on the best level, and the name of the
        colour; an empty text without a trend.

    """
    if not trend:
        return '', 'text'

    sign = TRENDS[trend]
    if trend == 'down':
        sign += f' +{ ((peak_ratio or 1.0) - 1) * 100:.0f}%'

    return sign, f'trend-{ trend }'


def timing(average: int) -> int | None:
    """
    Convert an average of a training.

    Args:
        average: Milliseconds, 0 for a DNF, -1 when timings are too few.

    Returns:
        Nanoseconds, None when timings are too few.

    """
    return None if average < 0 else average * MS_TO_NS_FACTOR


def cases_report(
        step: str, codes: list[str], trainings: Trainings,
) -> CasesReport:
    """
    Gather how the cases of a step stand.

    Args:
        step: The step listed.
        codes: Codes of its cases to tell about.
        trainings: What was trained of them.

    Returns:
        A row a case, and the recap of their cards, of which a step of a
        single case has none.

    """
    definition = STEP_CONFIGS[step]
    now = datetime.now(UTC)

    rows = []
    for code in sorted(codes):
        case = find_case(step, code)
        row = CaseRow(
            case.name, case.aliases[0] if case.aliases else '',
            format_term_timer_case_url(case),
        )
        training = trainings.cases.get(code)
        if training is not None:
            stats = Statistics(training.timings)
            row = row._replace(
                attempts=len(training.timings),
                last=training.last_date,
                best=timing(training.best) if training.timings else None,
                ao5=timing(stats.ao5),
                trend=stats.speed_trend,
                ao12=timing(stats.ao12),
            )
            card = training.fsrs_card
            if card is not None:
                row = row._replace(
                    state=fsrs_state_label(card)[0], due=card.due,
                    overdue=card.due <= now,
                )
        rows.append(row)

    states = []
    if definition.training_case is None:
        states = [
            StateRow(
                summary.label, summary.count, summary.overdue,
                [best * MS_TO_NS_FACTOR for best in summary.bests],
            )
            for summary in trainings.summarize_states(codes, now).values()
            if summary.count
        ]

    return CasesReport(definition.label, rows, states)


# What is told of a session, of a card and of an attempt


def restrict(pool: dict[str, int], count: int) -> str:
    """
    Tell how many cases are trained, out of how many.

    Args:
        pool: How many cases there are.
        count: How many matched the restrictions.

    Returns:
        The words.

    """
    words = [plural(pool['cases'], 'case')]
    if count != pool['cases']:
        words.append(f'{ count } matching')
    if pool['total'] != pool['cases']:
        words.append(f'{ pool["total"] } in all')

    return ', '.join(words)


def session_view(
        step: str, asked: dict[str, Any], pool: dict[str, int], *,
        scheduled: bool,
) -> Session:
    """
    Tell what a session trains, and what restricts it.

    Args:
        step: The step trained.
        asked: The options of the session, as the daemon takes them.
        pool: How many cases it goes through.
        scheduled: Whether FSRS chooses the cases.

    Returns:
        What to show of it.

    """
    definition = STEP_CONFIGS[step]
    free_play = asked['free_play']
    if definition.training_case is not None:
        return Session(
            definition.label,
            [('Selection', 'a new scramble each time')], free_play,
        )

    if asked['cases']:
        selection = 'cases asked for'
    elif asked['oldest'] > 0:
        selection = 'least practiced'
    elif asked['slowest'] > 0:
        selection = 'slowest'
    elif asked['random'] == -1:
        selection = 'random order'
    elif asked['random'] > 0:
        selection = 'drawn at random'
    elif scheduled:
        selection = 'spaced repetition'
    else:
        selection = 'all of them'

    facts = [('Pool', ''), ('Selection', selection)]
    restricted = False
    for label, name in (('Filter', 'filter'), ('State', 'state')):
        if asked[name]:
            restricted = True
            facts.append(
                (label, ' & '.join(word.lower() for word in asked[name])),
            )
    facts[0] = ('Pool', restrict(
        pool, pool['matching'] if restricted else pool['cases'],
    ))

    return Session(definition.label, facts, free_play)


def due_in(due: datetime, now: datetime) -> tuple[str, str]:
    """
    Tell when a card comes back.

    Args:
        due: Its date.
        now: The current one.

    Returns:
        How long it is, in days, or else in hours or in minutes, and the
        name of its colour.

    """
    days = (due.astimezone().date() - now.astimezone().date()).days
    if days > 0:
        return f'in { plural(days, "day") }', 'text'
    if days < 0:
        return f'overdue { plural(-days, "day") }', 'bad'

    seconds = (due - now).total_seconds()
    if abs(seconds) < MINUTE:
        return 'due now', 'caution'

    hours, minutes = divmod(math.ceil(abs(seconds) / MINUTE), 60)
    span = plural(hours, 'hour') if hours else plural(minutes, 'minute')

    return (
        (f'in { span }', 'text') if seconds > 0
        else (f'overdue { span }', 'caution')
    )


def review_note(
        told: 'Mapping[str, Any]', now: datetime,
) -> tuple[str, str]:
    """
    Tell if what the doctor sends to the trainer is waited for there.

    Args:
        told: The step, the case, when it is due and how many of the step
            are, as ``doctor.get`` gives them.
        now: The current date.

    Returns:
        The sentence and the name of its colour, both empty when there is
        nothing to review in the step.

    """
    step = told['step']
    if not told['case']:
        count = told['overdue']
        if not count:
            return '', ''
        return f'{ plural(count, f"{ step } case") } to review', 'caution'

    name = f'{ step } { told["case"] }'
    if told['due'] is None:
        return f'{ name }, never rated by the trainer', 'text'

    due, urgency = due_in(datetime.fromtimestamp(told['due'], UTC), now)

    return f'{ name }, review { due }', urgency


def card_view(card: 'Card | None') -> CardView:
    """
    Read a card.

    Args:
        card: The card, None for a case never rated.

    Returns:
        What to show of it.

    """
    if card is None:
        return CardView()

    steps = (
        RELEARNING_STEPS if card.state == State.Relearning else LEARNING_STEPS
    )
    due, urgency = due_in(card.due, datetime.now(UTC))

    return CardView(
        fsrs_state_label(card)[0],
        '' if card.step is None else f'{ card.step + 1 }/{ len(steps) }',
        due, urgency, card.stability, card.difficulty,
    )


def solution_tags(solution: Algorithm) -> str:
    """
    Colour the solution of a case.

    Args:
        solution: The solution.

    Returns:
        Its moves, with the tags of the theme.

    """
    return format_alg_triggers(
        format_alg_moves(
            format_alg_aufs(str(solution), pre_auf=True, post_auf=True),
        ),
        DEFAULT_TRIGGERS,
    )


def case_view(
        case: Case,
        data: dict[str, Any],
        timings: list[int],
        rotation: str = '',
        solution: Algorithm | None = None,
) -> CaseView:
    """
    Tell how a case stands before an attempt.

    Args:
        case: The case.
        data: What the daemon says of it.
        timings: Its times before the attempt, in milliseconds.
        rotation: How to hold the cube first.
        solution: Its solution, None or empty to keep it back.

    Returns:
        What to show of it, its card being left out.

    """
    stats = Statistics(timings)
    view = CaseView(
        case.name, case.aliases[0] if case.aliases else '',
        format_term_timer_case_url(case),
        attempt=data['attempt'],
        best=timing(stats.best) if timings else None,
        ao5=timing(stats.ao5), ao12=timing(stats.ao12),
        trend=speed_trend(stats.speed_trend, stats.peak_ratio),
        rotation=rotation,
    )
    if not solution:
        return view

    return view._replace(
        solution=solution_tags(solution),
        solution_page=format_alg_cubing_url(
            f'Solution for { case.name }'.replace(' ', '%20'),
            rotation, str(solution),
        ) + '&type=alg',
    )


def execution(solve: Solve) -> list[tuple[str, str]]:
    """
    Sum up how a case was turned.

    Args:
        solve: The attempt, made on a cube.

    Returns:
        Each figure and the name of its colour.

    """
    parts = [
        (f'{ solve.reconstruction.metrics.htm } HTM', 'htm'),
        (f'{ solve.tps:.2f} TPS', 'tps'),
    ]
    if solve.fluency > 0:
        parts.append(
            (f'{ solve.fluency }% fluency', fluency_tone(solve.fluency)),
        )
    if solve.all_missed_moves:
        parts.append(
            (f'{ solve.all_missed_moves } missed QTM', 'exec-overhead'),
        )
    if solve.execution_pauses:
        parts.append((plural(solve.execution_pauses, 'pause'), 'caution'))
    if solve.rotations:
        parts.append((plural(solve.rotations, 'rotation'), 'caution'))

    return parts


def step_moves(solve: Solve, step: StepSummary) -> str:
    """
    Write the moves of a step, and what they have too much.

    Args:
        solve: The attempt.
        step: The step, which has moves.

    Returns:
        The moves with the tags of the theme, then the turns of the last
        layer round the case and the moves over the shortest solution.

    """
    notes = [
        f'+{ turns } { name }'
        for turns, name in zip(
            step['aufs'], ('pre-AUF', 'post-AUF'), strict=True,
        )
        if turns
    ]
    if step['case']:
        optimal = get_case(
            step['name'].split(' ')[0], step['case'],
        ).optimal_htm
        excess = trim_aufs(
            step, step['moves_prettified'],
        ).metrics.htm - optimal if optimal else 0
        if excess > 0:
            notes.append(f'+{ excess } oHTM')

    moves = format_step_moves(solve, step, multiple=True)
    if notes:
        moves += f' [comment]// { " ".join(notes) }[/comment]'

    return moves


def executed_moves(solve: Solve) -> list[tuple[str, str]]:
    """
    Tell the moves made, step by step.

    Args:
        solve: The attempt.

    Returns:
        The name of each step having moves, empty for a lone one, and its
        moves with the tags of the theme.

    """
    if not solve.method_applied:
        return []

    steps = [step for step in solve.method_applied.summary if step['moves']]

    return [
        (
            step['name'].split(' ')[0] if len(steps) > 1 else '',
            step_moves(solve, step),
        )
        for step in steps
    ]


def summary_view(
        label: str,
        trained: list[tuple[Case, int]],
        cards: 'dict[str, Card | None]',
        updated: int = 0,
) -> Summary:
    """
    Sum a session up.

    Args:
        label: Name of the step.
        trained: The case and the time of each attempt, in nanoseconds, of
            which there is one at least.
        cards: The cards by code, as they are once the session is over.
        updated: How many of them were reviewed.

    Returns:
        What to show of it.

    """
    stats = Statistics([time for _, time in trained])

    cases: dict[str, tuple[Case, list[int]]] = {}
    for case, time in trained:
        cases.setdefault(case.code, (case, []))[1].append(time)

    rows = []
    for code, (case, times) in sorted(cases.items()):
        done = Statistics(times)
        card = cards.get(code)
        rows.append(CaseSummary(
            case.name, case.aliases[0] if case.aliases else '',
            format_term_timer_case_url(case),
            done.total, done.mean, done.best,
            card_view(card) if card else None,
        ))

    return Summary(
        label, stats.total, stats.total_time, stats.mean, stats.best,
        stats.worst, rows, updated,
    )
