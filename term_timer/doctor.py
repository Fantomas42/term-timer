"""
Comprehensive solve diagnostics and issue detection.

This module analyzes solve performance at both global and step-specific levels,
identifying issues across multiple categories with severity ratings and
estimated impact. Output is formatted to generate personalized improvement
recommendations.

Per-solve diagnostics can also be aggregated over a window of solves into
findings, separating structural weaknesses (high frequency) from one-off
incidents, for the doctor command.
"""
from collections import Counter
from enum import StrEnum
from math import sqrt
from operator import itemgetter
from statistics import fmean
from statistics import median
from statistics import stdev
from typing import TYPE_CHECKING
from typing import Final
from typing import NotRequired
from typing import TypedDict

from cubing_algs.cases import get_case

from term_timer.constants import FLUENCY_LOW_THRESHOLD
from term_timer.constants import FLUENCY_MEDIUM_THRESHOLD
from term_timer.constants import FLUENCY_STEP_LOW_THRESHOLD
from term_timer.constants import FLUENCY_STEP_MEDIUM_THRESHOLD
from term_timer.constants import SECOND

if TYPE_CHECKING:
    from cubing_algs.cases import Case

    from term_timer.methods.annotations import StepSummary
    from term_timer.solve import Solve


class DiagnosticSeverity(StrEnum):
    """Severity levels for detected issues."""

    CRITICAL = 'critical'
    HIGH = 'high'
    MEDIUM = 'medium'
    LOW = 'low'


class DiagnosticCategory(StrEnum):
    """Categories of solve diagnostics."""

    EFFICIENCY_MOVECOUNT = 'efficiency_movecount'
    EFFICIENCY_TRANSITIONS = 'efficiency_transitions'
    EFFICIENCY_ALGORITHMS = 'efficiency_algorithms'
    EXECUTION_SPEED = 'execution_speed'
    EXECUTION_PAUSES = 'execution_pauses'
    EXECUTION_FLUENCY = 'execution_fluency'
    RECOGNITION_SLOW = 'recognition_slow'
    PLANNING_CROSS = 'planning_cross'
    PLANNING_LOOKAHEAD = 'planning_lookahead'
    AUFS_EXCESSIVE = 'aufs_excessive'
    ROTATIONS_EXCESSIVE = 'rotations_excessive'
    TIMING_DISTRIBUTION = 'timing_distribution'


TPS_LOW_THRESHOLD: Final = 1.5
TPS_MEDIUM_THRESHOLD: Final = 2.3
TPS_EXPECTED_MIN: Final = 2.5

PAUSE_PERCENT_TARGET: Final = 10.0
PAUSE_PERCENT_HIGH_THRESHOLD: Final = 15.0
PAUSE_PERCENT_CRITICAL_THRESHOLD: Final = 20.0

FLUENCY_IMPACT_FACTOR: Final = 0.15

TIMING_MEDIUM_FACTOR: Final = 1.1
TIMING_HIGH_FACTOR: Final = 1.25

# Moves a case may take to adjust the upper layer, before and after it
AUF_ALLOWANCE: Final = 2

# What follows a command to train a single case, and how many times that
# case has to cost something before being named: under that, which one
# comes first is a draw.
CASE_OPTION: Final = ' -c '
CASE_MIN_COUNT: Final = 3

# A pair stands out from the others past that many standard errors, both
# phases of four pairs being looked at, and never on fewer solves
PAIR_COUNT: Final = 4
PAIR_ERRORS: Final = 3
PAIR_MIN_SOLVES: Final = 10

# What to do of the pauses, and what to run, by the step losing the most in
# them. The last one is for the steps of another method, without a trainer.
PAUSE_ADVICE: Final[dict[str, tuple[str, str]]] = {
    'Cross': (
        (
            'Plan the whole cross during inspection, until no piece is left to '
            'look for. A slower cross turned without a stop beats a fast start.'
        ),
        'term-timer train -s cross',
    ),
    'F2L': (
        (
            'Look for the next pair while inserting the current one. Slow '
            'solves at 50-70% speed, turned without a stop, train this best.'
        ),
        'term-timer train -s f2l',
    ),
    'OLL': (
        (
            'Drill your OLL algorithms until they run from end to end without '
            'a stop. Slow down where you hesitate rather than pausing.'
        ),
        'term-timer train -s oll',
    ),
    'PLL': (
        (
            'Drill your PLL algorithms until they run from end to end without '
            'a stop. Slow down where you hesitate rather than pausing.'
        ),
        'term-timer train -s pll',
    ),
    '': (
        (
            'Look ahead in every step: identify the next case before finishing '
            'the current one. Slow solves with continuous turning train this '
            'best.'
        ),
        '',
    ),
}

SEVERITY_RANK: Final[dict[DiagnosticSeverity, int]] = {
    DiagnosticSeverity.CRITICAL: 0,
    DiagnosticSeverity.HIGH: 1,
    DiagnosticSeverity.MEDIUM: 2,
    DiagnosticSeverity.LOW: 3,
}

CATEGORY_LABELS: Final[dict[DiagnosticCategory, str]] = {
    DiagnosticCategory.EFFICIENCY_MOVECOUNT: 'Wasted moves in steps',
    DiagnosticCategory.EFFICIENCY_TRANSITIONS: 'Wasted moves in transitions',
    DiagnosticCategory.EFFICIENCY_ALGORITHMS: 'Algorithm efficiency',
    DiagnosticCategory.EXECUTION_SPEED: 'Turning speed',
    DiagnosticCategory.EXECUTION_PAUSES: 'Pauses',
    DiagnosticCategory.EXECUTION_FLUENCY: 'Turning rhythm',
    DiagnosticCategory.RECOGNITION_SLOW: 'Recognition',
    DiagnosticCategory.PLANNING_CROSS: 'Cross planning',
    DiagnosticCategory.PLANNING_LOOKAHEAD: 'Lookahead',
    DiagnosticCategory.AUFS_EXCESSIVE: 'AUF adjustments',
    DiagnosticCategory.ROTATIONS_EXCESSIVE: 'Cube rotations',
    DiagnosticCategory.TIMING_DISTRIBUTION: 'Time share',
}

# Categories whose ideal is evidently zero: the measured count reads
# alone, no norm is displayed next to it.
ZERO_IDEAL_CATEGORIES: Final = frozenset({
    DiagnosticCategory.EFFICIENCY_MOVECOUNT,
    DiagnosticCategory.EFFICIENCY_TRANSITIONS,
    DiagnosticCategory.AUFS_EXCESSIVE,
    DiagnosticCategory.ROTATIONS_EXCESSIVE,
})

# Metrics normed on a range target (e.g. PLL recognition 5-10%): the
# norm displayed in descriptions is the top of the acceptable range,
# not the low ideal displayed for threshold-based expected values.
NORM_HIGH_METRICS: Final = frozenset({
    'recognition_percent',
    'step_recognition_percent',
})


class Diagnostic(TypedDict):
    """
    Represents a detected performance diagnostic.

    Attributes:
        severity: How critical the issue is (critical/high/medium/low)
        category: Diagnostic category (efficiency, execution, recognition, etc.)
        impact_seconds: Estimated potential time improvement (seconds)
        location: Where the issue occurs ('global' or step name)
        metric_name: Name of the metric involved
        actual_value: Measured value
        expected_value: Target/norm value
        description: Human-readable issue description
        recommendation: Specific training exercise to address issue
        command: Command to practice this issue
        breakdown: Seconds lost in each step, the costliest first, told
            when they fall in several ones

    """

    severity: DiagnosticSeverity
    category: DiagnosticCategory
    impact_seconds: float
    location: str
    metric_name: str
    actual_value: float
    expected_value: float | tuple[float, float]
    description: str
    recommendation: str
    command: str
    breakdown: NotRequired[dict[str, float]]


class DiagnosticGroup(TypedDict):
    """
    Represents diagnostics aggregated by location.

    Attributes:
        location: Where the issues occur ('global' or step name)
        command: Command to practice the issues of the group
        impact_seconds: Time improvement of its costliest diagnostic
            (seconds): the others overlap it, a sum would count twice
        diagnostics: Diagnostics detected at this location

    """

    location: str
    command: str
    impact_seconds: float
    diagnostics: list[Diagnostic]


class DoctorFinding(TypedDict):
    """
    Represents a diagnostic aggregated over a window of solves.

    Attributes:
        location: Where the issue occurs ('global' or step name)
        category: Diagnostic category (efficiency, execution, etc.)
        metric_name: Name of the metric involved
        severity: Most frequent severity across occurrences
        count: Number of solves where the diagnostic fired
        frequency: Share of solves affected (0.0-1.0)
        impact_per_solve: Expected gain averaged over the whole window
        impact_deviation: Standard deviation of that gain from a solve to
            another, a solve without the diagnostic counting for 0
        typical_value: Median of measured values when the check fires
        expected_value: Typical target/norm value across occurrences
        recommendation: Training advice of the modal severity tier
        command: Command to practice what costs the most across occurrences
        breakdown: Seconds lost in each step, averaged over the whole
            window, the costliest first, told as in a diagnostic

    """

    location: str
    category: DiagnosticCategory
    metric_name: str
    severity: DiagnosticSeverity
    count: int
    frequency: float
    impact_per_solve: float
    impact_deviation: float
    typical_value: float
    expected_value: float | tuple[float, float]
    recommendation: str
    command: str
    breakdown: NotRequired[dict[str, float]]


class DoctorFindingGroup(TypedDict):
    """
    Represents findings aggregated by location.

    Attributes:
        location: Where the issues occur ('global' or step name)
        command: Command to practice the issues of the group
        impact_per_solve: Expected gain per solve of its costliest finding
            (seconds): the others overlap it, a sum would count twice
        findings: Findings detected at this location

    """

    location: str
    command: str
    impact_per_solve: float
    findings: list[DoctorFinding]


class PairTimes(TypedDict):
    """
    Represents the time taken by a pair of the F2L.

    Attributes:
        recognition: Seconds spent finding it
        execution: Seconds spent inserting it

    """

    recognition: float
    execution: float


class SlowPair(TypedDict):
    """
    Represents a pair slower than the others over a window of solves.

    Attributes:
        pair: Its rank, 1 for the first one solved
        phase: What is slow, ``recognition`` or ``execution``
        gap: Seconds over the average of the other pairs

    """

    pair: int
    phase: str
    gap: float


def check_global_efficiency(solve: 'Solve') -> list[Diagnostic]:
    """
    Detect efficiency issues at the global solve level.

    Checks for:
    - Wasted moves within step execution (do-undo sequences)
    - Transition inefficiencies between steps

    Args:
        solve: Solve instance with reconstruction data

    Returns:
        List of detected efficiency issues

    """
    issues: list[Diagnostic] = []

    step_missed_moves = solve.step_missed_moves
    transition_missed_moves = solve.transition_missed_moves
    spm = solve.move_speed * 1.05 / SECOND

    if step_missed_moves > 10:
        issues.append(
            {
                'severity': DiagnosticSeverity.CRITICAL,
                'category': DiagnosticCategory.EFFICIENCY_MOVECOUNT,
                'impact_seconds': step_missed_moves * spm,
                'location': 'global',
                'metric_name': 'step_missed_moves',
                'actual_value': float(step_missed_moves),
                'expected_value': 0.0,
                'description': (
                    f'{step_missed_moves} QTM wasted within steps on '
                    'do-undo sequences and corrections.'
                ),
                'recommendation': (
                    'Practice slow solves with deliberate, clean turning - '
                    'no correction is acceptable. Drill the algorithms that '
                    'produce fixes until they run clean at speed.'
                ),
                'command': '',
            },
        )
    elif step_missed_moves > 5:
        issues.append(
            {
                'severity': DiagnosticSeverity.HIGH,
                'category': DiagnosticCategory.EFFICIENCY_MOVECOUNT,
                'impact_seconds': step_missed_moves * spm,
                'location': 'global',
                'metric_name': 'step_missed_moves',
                'actual_value': float(step_missed_moves),
                'expected_value': 0.0,
                'description': (
                    f'{step_missed_moves} QTM wasted within steps on '
                    'do-undo sequences and corrections.'
                ),
                'recommendation': (
                    'Focus on clean algorithm execution without '
                    'corrections, even at lower speed.'
                ),
                'command': '',
            },
        )

    if transition_missed_moves > 5:
        issues.append(
            {
                'severity': DiagnosticSeverity.HIGH,
                'category': DiagnosticCategory.EFFICIENCY_TRANSITIONS,
                'impact_seconds': transition_missed_moves * spm,
                'location': 'global',
                'metric_name': 'transition_missed_moves',
                'actual_value': float(transition_missed_moves),
                'expected_value': 0.0,
                'description': (
                    f'{transition_missed_moves} QTM wasted in transitions '
                    'between steps.'
                ),
                'recommendation': (
                    'Fully recognize the next case before turning: a wasted '
                    'correction costs more than a slightly longer look.'
                ),
                'command': '',
            },
        )

    return issues


def sort_breakdown(breakdown: dict[str, float]) -> dict[str, float]:
    """
    Put the costliest steps first, and leave out the ones costing nothing.

    Args:
        breakdown: Seconds lost in each step.

    Returns:
        The same, sorted.

    """
    return {
        step: seconds
        for step, seconds in sorted(
            breakdown.items(), key=itemgetter(1), reverse=True,
        )
        if seconds > 0
    }


def pause_breakdown(solve: 'Solve') -> dict[str, float]:
    """
    Tell in which steps the pauses of a solve fall.

    The pairs count together, and so does a cross with the pairs it took
    along: that is how they are trained.

    Args:
        solve: Solve instance with reconstruction data

    Returns:
        Seconds lost in each step, the costliest first.

    """
    breakdown: dict[str, float] = {}
    for name, lost in solve.step_pause_times.items():
        step = next((kind for kind in ('Cross', 'F2L') if kind in name), name)
        breakdown[step] = breakdown.get(step, 0.0) + lost / SECOND

    return sort_breakdown(breakdown)


def pause_advice(breakdown: dict[str, float]) -> tuple[str, str]:
    """
    Advise on the pauses, from the step where most of them fall.

    Args:
        breakdown: Seconds lost in each step, the costliest first.

    Returns:
        The recommendation, and the command, empty without a trainer.

    """
    return PAUSE_ADVICE.get(next(iter(breakdown), ''), PAUSE_ADVICE[''])


def check_global_execution(solve: 'Solve') -> list[Diagnostic]:
    """
    Detect execution issues at the global solve level.

    Checks for:
    - Low TPS (turns per second)
    - Excessive pauses
    - Poor fluency

    Args:
        solve: Solve instance with reconstruction data

    Returns:
        List of detected execution issues

    """
    issues: list[Diagnostic] = []

    if solve.tps < TPS_LOW_THRESHOLD:
        estimated_impact = (
            (1 / solve.tps - 1 / TPS_EXPECTED_MIN) * solve.recorded_count
            if solve.tps > 0 else 0
        )
        issues.append(
            {
                'severity': DiagnosticSeverity.HIGH,
                'category': DiagnosticCategory.EXECUTION_SPEED,
                'impact_seconds': estimated_impact,
                'location': 'global',
                'metric_name': 'tps',
                'actual_value': solve.tps,
                'expected_value': TPS_EXPECTED_MIN,
                'description': (
                    f'Low TPS at {solve.tps:.2f} over the full solve, '
                    f'pauses included (norm {TPS_EXPECTED_MIN:g}).'
                ),
                'recommendation': (
                    'Drill fingertricks for all basic moves and run '
                    'algorithms at increasing speed. If pause diagnostics '
                    'also fired, fix those first - dead time lowers TPS as '
                    'much as slow turning.'
                ),
                'command': '',
            },
        )
    elif solve.tps < TPS_MEDIUM_THRESHOLD:
        estimated_impact = (
            (1 / solve.tps - 1 / TPS_EXPECTED_MIN) * solve.recorded_count
            if solve.tps > 0 else 0
        )
        issues.append(
            {
                'severity': DiagnosticSeverity.MEDIUM,
                'category': DiagnosticCategory.EXECUTION_SPEED,
                'impact_seconds': estimated_impact,
                'location': 'global',
                'metric_name': 'tps',
                'actual_value': solve.tps,
                'expected_value': TPS_EXPECTED_MIN,
                'description': (
                    f'Moderate TPS at {solve.tps:.2f} over the full solve, '
                    f'pauses included (norm {TPS_EXPECTED_MIN:g}).'
                ),
                'recommendation': (
                    'Work on fingertrick efficiency to keep turning '
                    'continuous. If pause diagnostics also fired, fix '
                    'those first.'
                ),
                'command': '',
            },
        )

    pause_percent = (
        100 * solve.execution_pause_time / solve.time
        if solve.time else 0.0
    )
    pause_expected = (PAUSE_PERCENT_TARGET, PAUSE_PERCENT_HIGH_THRESHOLD)
    # What reaching the target gives back, not all the time paused.
    pause_impact = (
        solve.execution_pause_time
        - solve.time * PAUSE_PERCENT_TARGET / 100
    ) / SECOND
    if pause_percent > PAUSE_PERCENT_HIGH_THRESHOLD:
        breakdown = pause_breakdown(solve)
        recommendation, command = pause_advice(breakdown)
        where = f', above all in {next(iter(breakdown))}' if breakdown else ''
        issues.append(
            {
                'severity': (
                    DiagnosticSeverity.CRITICAL
                    if pause_percent > PAUSE_PERCENT_CRITICAL_THRESHOLD
                    else DiagnosticSeverity.HIGH
                ),
                'category': DiagnosticCategory.EXECUTION_PAUSES,
                'impact_seconds': pause_impact,
                'location': 'global',
                'metric_name': 'execution_pause_percent',
                'actual_value': pause_percent,
                'expected_value': pause_expected,
                'description': (
                    f'{solve.execution_pauses} pauses eat '
                    f'{pause_percent:.1f}% of solve time{where} '
                    f'(norm {PAUSE_PERCENT_TARGET:g}%).'
                ),
                'recommendation': recommendation,
                'command': command,
                'breakdown': breakdown,
            },
        )

    fluency = solve.fluency
    # A solve of two moves or less has no meaningful rhythm.
    if 0 < fluency < FLUENCY_LOW_THRESHOLD:
        issues.append(
            {
                'severity': DiagnosticSeverity.HIGH,
                'category': DiagnosticCategory.EXECUTION_FLUENCY,
                'impact_seconds': (
                    solve.execution_time / SECOND
                    * (FLUENCY_MEDIUM_THRESHOLD - fluency)
                    / FLUENCY_MEDIUM_THRESHOLD
                    * FLUENCY_IMPACT_FACTOR
                ),
                'location': 'global',
                'metric_name': 'fluency',
                'actual_value': float(fluency),
                'expected_value': (float(FLUENCY_MEDIUM_THRESHOLD), 100.0),
                'description': (
                    f'Move timing is highly uneven, fluency at {fluency}% '
                    f'(norm {FLUENCY_MEDIUM_THRESHOLD}%).'
                ),
                'recommendation': (
                    'Drill your algorithms until they run at an even '
                    'rhythm, without regrips. Favor smooth, consistent '
                    'turning over burst speed.'
                ),
                'command': '',
            },
        )
    elif 0 < fluency < FLUENCY_MEDIUM_THRESHOLD:
        issues.append(
            {
                'severity': DiagnosticSeverity.MEDIUM,
                'category': DiagnosticCategory.EXECUTION_FLUENCY,
                'impact_seconds': (
                    solve.execution_time / SECOND
                    * (FLUENCY_MEDIUM_THRESHOLD - fluency)
                    / FLUENCY_MEDIUM_THRESHOLD
                    * FLUENCY_IMPACT_FACTOR
                ),
                'location': 'global',
                'metric_name': 'fluency',
                'actual_value': float(fluency),
                'expected_value': (float(FLUENCY_MEDIUM_THRESHOLD), 100.0),
                'description': (
                    f'Some unevenness in turning rhythm, fluency at '
                    f'{fluency}% (norm {FLUENCY_MEDIUM_THRESHOLD}%).'
                ),
                'recommendation': (
                    'Work on consistent fingertricks and avoid regrips '
                    'during algorithms.'
                ),
                'command': '',
            },
        )

    return issues


def check_global_rotation(solve: 'Solve') -> list[Diagnostic]:
    """
    Detect rotation-related issues at the global solve level.

    Checks for:
    - Excessive cube rotations
    - Excessive AUF moves

    Args:
        solve: Solve instance with reconstruction data

    Returns:
        List of detected rotation issues

    """
    issues: list[Diagnostic] = []

    rotations = solve.rotations
    spm = solve.move_speed * 1.2 / SECOND

    if rotations > 8:
        estimated_impact = rotations * spm
        issues.append(
            {
                'severity': DiagnosticSeverity.HIGH,
                'category': DiagnosticCategory.ROTATIONS_EXCESSIVE,
                'impact_seconds': estimated_impact,
                'location': 'global',
                'metric_name': 'rotations',
                'actual_value': float(rotations),
                'expected_value': (0.0, 4.0),
                'description': (
                    f'{rotations} cube rotations during the solve.'
                ),
                'recommendation': (
                    'Learn rotationless alternatives (back-slot insertions, '
                    'wide moves) for the F2L cases that make you rotate.'
                ),
                'command': '',
            },
        )
    elif rotations > 4:
        estimated_impact = rotations * spm
        issues.append(
            {
                'severity': DiagnosticSeverity.MEDIUM,
                'category': DiagnosticCategory.ROTATIONS_EXCESSIVE,
                'impact_seconds': estimated_impact,
                'location': 'global',
                'metric_name': 'rotations',
                'actual_value': float(rotations),
                'expected_value': (0.0, 4.0),
                'description': (
                    f'{rotations} cube rotations during the solve.'
                ),
                'recommendation': (
                    'Identify which F2L cases make you rotate and learn '
                    'rotation-free alternatives.'
                ),
                'command': '',
            },
        )

    aufs = solve.aufs
    if aufs > 6:
        estimated_impact = (aufs - 6) * solve.move_speed / SECOND
        issues.append(
            {
                'severity': DiagnosticSeverity.MEDIUM,
                'category': DiagnosticCategory.AUFS_EXCESSIVE,
                'impact_seconds': estimated_impact,
                'location': 'global',
                'metric_name': 'aufs',
                'actual_value': float(aufs),
                'expected_value': (0.0, 6.0),
                'description': (
                    f'{aufs} QTM spent in AUF adjustments around algorithms.'
                ),
                'recommendation': (
                    'Learn OLL/PLL variants that minimize AUF from your '
                    'usual angles.'
                ),
                'command': '',
            },
        )

    return issues


def check_global_recognition(solve: 'Solve') -> list[Diagnostic]:
    """
    Detect recognition-related issues at the global solve level.

    Checks for:
    - Excessive recognition time
    - Poor recognition vs execution balance

    Args:
        solve: Solve instance with reconstruction data

    Returns:
        List of detected recognition issues

    """
    issues: list[Diagnostic] = []

    if not solve.method_applied:
        return issues
    solve_norms = solve.method_applied.norms.get('solve')
    if solve_norms is None:
        return issues
    rec_norm = solve_norms['recognition']
    rec_norm_max = rec_norm.high
    # No-flag range: HIGH fires past 1.25x the norm, CRITICAL past 2x.
    rec_limit = rec_norm_max * 1.25
    rec_expected = (rec_norm.low, rec_limit)

    rec_percent = solve.recognition_percent

    if rec_percent > rec_norm_max * 2:
        estimated_impact = solve.recognition_pause_time / SECOND
        issues.append(
            {
                'severity': DiagnosticSeverity.CRITICAL,
                'category': DiagnosticCategory.RECOGNITION_SLOW,
                'impact_seconds': estimated_impact,
                'location': 'global',
                'metric_name': 'recognition_percent',
                'actual_value': rec_percent,
                'expected_value': rec_expected,
                'description': (
                    f'Recognition takes {rec_percent:.1f}% of solve time '
                    f'(norm {rec_norm_max:g}%).'
                ),
                'recommendation': (
                    'Drill case recognition with the trainer until '
                    'identification is instant. Read the next case during '
                    'the current step - pair during cross, PLL during OLL - '
                    'to shrink every transition.'
                ),
                'command': 'term-timer train -s ll',
            },
        )
    elif rec_percent > rec_limit:
        estimated_impact = solve.recognition_pause_time / SECOND
        issues.append(
            {
                'severity': DiagnosticSeverity.HIGH,
                'category': DiagnosticCategory.RECOGNITION_SLOW,
                'impact_seconds': estimated_impact,
                'location': 'global',
                'metric_name': 'recognition_percent',
                'actual_value': rec_percent,
                'expected_value': rec_expected,
                'description': (
                    f'Recognition takes {rec_percent:.1f}% of solve time '
                    f'(norm {rec_norm_max:g}%).'
                ),
                'recommendation': (
                    'Drill recognition for the cases that are slow to '
                    'identify. Reading the next case while executing the '
                    'current step removes this dead time.'
                ),
                'command': 'term-timer train -s ll',
            },
        )

    return issues


def check_step_fluency(
    step_name: str,
    fluency: int,
    execution: int,
    command: str,
) -> list[Diagnostic]:
    """
    Detect uneven turning rhythm within a single step.

    Step fluency is measured on execution only, without the recognition
    phase that precedes the step, so it is compared to thresholds much
    higher than the whole-solve ones.

    Args:
        step_name: Where the issue occurs, used as diagnostic location
        fluency: Fluency score of the step (0-100)
        execution: Execution duration of the step in nanoseconds
        command: Command to practice this step

    Returns:
        List of detected fluency diagnostics

    """
    diagnostics: list[Diagnostic] = []

    # A step of two moves or less has no meaningful rhythm.
    if fluency <= 0 or fluency >= FLUENCY_STEP_MEDIUM_THRESHOLD:
        return diagnostics

    severity = (
        DiagnosticSeverity.HIGH
        if fluency < FLUENCY_STEP_LOW_THRESHOLD
        else DiagnosticSeverity.MEDIUM
    )

    diagnostics.append(
        {
            'severity': severity,
            'category': DiagnosticCategory.EXECUTION_FLUENCY,
            'impact_seconds': (
                execution / SECOND
                * (FLUENCY_STEP_MEDIUM_THRESHOLD - fluency)
                / FLUENCY_STEP_MEDIUM_THRESHOLD
                * FLUENCY_IMPACT_FACTOR
            ),
            'location': step_name,
            'metric_name': 'fluency',
            'actual_value': float(fluency),
            'expected_value': (float(FLUENCY_STEP_MEDIUM_THRESHOLD), 100.0),
            'description': (
                f'{step_name} turning rhythm is uneven, fluency at '
                f'{fluency}% (norm {FLUENCY_STEP_MEDIUM_THRESHOLD}%).'
            ),
            'recommendation': (
                'Drill this step at a steady rhythm until the fingertricks '
                'chain without regrips. Raise speed only once the timing '
                'is even.'
            ),
            'command': command,
        },
    )

    return diagnostics


def check_step_cross(
    solve: 'Solve',
    step: 'StepSummary',
) -> list[Diagnostic]:
    """
    Detect issues specific to the Cross step.

    Checks for:
    - Inefficient cross (above move norm)
    - High cross time percentage

    Args:
        solve: Solve instance with reconstruction data
        step: Step summary for Cross

    Returns:
        List of detected Cross-specific diagnostics

    """
    diagnostics: list[Diagnostic] = []

    if not solve.method_applied:
        return diagnostics

    if step['type'] == 'skipped':
        return diagnostics

    norms = solve.method_applied.norms
    step_name = step['name']
    # Detection cannot distinguish a planned XCross from a fortuitous
    # merge of cross and F2L pairs, so extended crosses are compared to
    # the combined norm (cross + n pairs) instead of planned-XCross norms.
    pair_count = step_name.count('X')
    move_norm = norms['moves']['Cross']
    if pair_count:
        pair_norm = norms['moves']['F2L'] / 4
        move_norm += pair_count * pair_norm
    percent_norm = norms['percent'].get(step_name, norms['percent']['Cross'])
    # Displayed range matches the triggers below: target is the move
    # norm, with a +2 tolerance before the MEDIUM diagnostic fires.
    expected_moves: tuple[float, float] = (
        float(move_norm), float(move_norm + 2),
    )
    spm = solve.move_speed / SECOND
    htm = step['moves_prettified'].metrics.htm

    if htm > move_norm + 4:
        extra_moves = htm - move_norm
        diagnostics.append(
            {
                'severity': DiagnosticSeverity.HIGH,
                'category': DiagnosticCategory.PLANNING_CROSS,
                'impact_seconds': extra_moves * spm,
                'location': step_name,
                'metric_name': 'htm',
                'actual_value': float(htm),
                'expected_value': expected_moves,
                'description': (
                    f'{step_name} used {htm} HTM (norm {move_norm:g}).'
                ),
                'recommendation': (
                    'Plan the complete cross during inspection and commit '
                    'to it. Practice finding shorter solutions with the '
                    'cross trainer.'
                ),
                'command': 'term-timer train -s cross',
            },
        )
    elif htm > move_norm + 2:
        extra_moves = htm - move_norm
        diagnostics.append(
            {
                'severity': DiagnosticSeverity.MEDIUM,
                'category': DiagnosticCategory.PLANNING_CROSS,
                'impact_seconds': extra_moves * spm,
                'location': step_name,
                'metric_name': 'htm',
                'actual_value': float(htm),
                'expected_value': expected_moves,
                'description': (
                    f'{step_name} used {htm} HTM (norm {move_norm:g}).'
                ),
                'recommendation': (
                    'Use full inspection time to find a shorter cross '
                    'before executing.'
                ),
                'command': 'term-timer train -s cross',
            },
        )

    percent_limit = percent_norm * TIMING_MEDIUM_FACTOR
    if step['total_percent'] > percent_limit:
        severity = (
            DiagnosticSeverity.HIGH
            if step['total_percent'] > percent_norm * TIMING_HIGH_FACTOR
            else DiagnosticSeverity.MEDIUM
        )
        estimated_impact = (
            (step['total_percent'] - percent_norm) / 100
            * solve.time / SECOND
        )
        diagnostics.append(
            {
                'severity': severity,
                'category': DiagnosticCategory.TIMING_DISTRIBUTION,
                'impact_seconds': estimated_impact,
                'location': step_name,
                'metric_name': 'total_percent',
                'actual_value': step['total_percent'],
                'expected_value': (percent_norm, percent_limit),
                'description': (
                    f'{step_name} took {step["total_percent"]:.1f}% of '
                    f'solve time (norm {percent_norm:g}%).'
                ),
                'recommendation': (
                    'Bring cross execution to full speed, and plan the '
                    'first F2L pair during cross to erase the transition.'
                ),
                'command': 'term-timer train -s cross',
            },
        )

    diagnostics.extend(
        check_step_fluency(
            step_name,
            solve.compute_fluency(step['moves']),
            step['execution'],
            'term-timer train -s cross',
        ),
    )

    return diagnostics


def check_step_f2l(
    solve: 'Solve',
    step: 'StepSummary',
) -> list[Diagnostic]:
    """
    Detect issues specific to the F2L step.

    Checks for:
    - Excessive F2L time percentage
    - High recognition time in F2L

    Only called for the aggregated virtual F2L step (CF4OP) or the single
    F2L step (CFOP). Individual pair substeps are not checked here.

    Args:
        solve: Solve instance with reconstruction data
        step: Step summary for the F2L step or virtual aggregate

    Returns:
        List of detected F2L-specific diagnostics

    """
    diagnostics: list[Diagnostic] = []

    if not solve.method_applied:
        return diagnostics

    norms = solve.method_applied.norms
    recognition = norms.get('recognition', {})
    step_name = step['name']
    percent_norm = norms['percent']['F2L']
    rec_norm = recognition.get(step_name) or recognition.get('F2L')

    percent_limit = percent_norm * TIMING_MEDIUM_FACTOR
    if step['total_percent'] > percent_limit:
        severity = (
            DiagnosticSeverity.HIGH
            if step['total_percent'] > percent_norm * TIMING_HIGH_FACTOR
            else DiagnosticSeverity.MEDIUM
        )
        estimated_impact = (
            (step['total_percent'] - percent_norm) / 100
            * solve.time / SECOND
        )
        diagnostics.append(
            {
                'severity': severity,
                'category': DiagnosticCategory.TIMING_DISTRIBUTION,
                'impact_seconds': estimated_impact,
                'location': step_name,
                'metric_name': 'total_percent',
                'actual_value': step['total_percent'],
                'expected_value': (percent_norm, percent_limit),
                'description': (
                    f'{step_name} took {step["total_percent"]:.1f}% of '
                    f'solve time (norm {percent_norm:g}%).'
                ),
                'recommendation': (
                    'Drill your slowest F2L cases for efficient solutions. '
                    'If lookahead diagnostics also fired, pair-finding time '
                    'is the first lever.'
                ),
                'command': 'term-timer train -s f2l',
            },
        )

    if rec_norm is not None and (
            step['step_recognition_percent'] > rec_norm.high
    ):
        estimated_impact = (
            (step['step_recognition_percent'] - rec_norm.high) / 100
            * step['total'] / SECOND
        )
        diagnostics.append(
            {
                'severity': DiagnosticSeverity.HIGH,
                'category': DiagnosticCategory.PLANNING_LOOKAHEAD,
                'impact_seconds': estimated_impact,
                'location': step_name,
                'metric_name': 'step_recognition_percent',
                'actual_value': step['step_recognition_percent'],
                'expected_value': rec_norm,
                'description': (
                    f'{step_name} recognition, mostly spent finding the '
                    f'next pair, is '
                    f'{step["step_recognition_percent"]:.1f}% of step time '
                    f'(norm {rec_norm.high:g}%).'
                ),
                'recommendation': (
                    'Track the next pair while inserting the current one, '
                    'at reduced speed if needed so turning never stops. '
                    'This single habit builds lookahead.'
                ),
                'command': 'term-timer train -s f2l',
            },
        )

    # The aggregated F2L step spans the transitions between pairs, whose
    # lookahead pauses would dominate its rhythm: fluency is averaged over
    # the individual pairs instead. Methods without pair substeps expose
    # no usable measure and are left alone.
    pairs = [
        pair_fluency
        for pair in solve.method_applied.summary
        if pair['type'] == 'substep' and 'F2L' in pair['name']
        if (pair_fluency := solve.compute_fluency(pair['moves'])) > 0
    ]
    if pairs:
        diagnostics.extend(
            check_step_fluency(
                step_name,
                round(sum(pairs) / len(pairs)),
                step['execution'],
                'term-timer train -s f2l',
            ),
        )

    return diagnostics


def algorithm_advice(case: 'Case', htm: int) -> str:
    """
    Advise on a case done in too many moves.

    The best of some cases is so short that their main algorithm, done
    without a mistake, is too long: the algorithm is then to change.

    Args:
        case: The case.
        htm: The moves it took, its AUFs included.

    Returns:
        The recommendation.

    """
    main_htm = case.parsed_main_algorithm.metrics.htm
    if main_htm <= htm <= main_htm + AUF_ALLOWANCE:
        return (
            'This is as long as the main algorithm of the case, turned '
            'without a mistake. Learn a shorter one rather than drilling it.'
        )

    return (
        'Compare your algorithm for this case against shorter ones, and '
        'check the reconstruction for added moves.'
    )


def check_step_oll(
    solve: 'Solve',
    step: 'StepSummary',
) -> list[Diagnostic]:
    """
    Detect issues specific to the OLL step.

    Checks for:
    - High recognition time
    - Excessive move count

    Args:
        solve: Solve instance with reconstruction data
        step: Step summary for OLL

    Returns:
        List of detected OLL-specific diagnostics

    """
    diagnostics: list[Diagnostic] = []

    if not solve.method_applied:
        return diagnostics

    if step['type'] == 'skipped' or step['case'] == 'SKIP':
        return diagnostics

    norms = solve.method_applied.norms
    case_name = step['case']
    oll_cmd = (
        f'term-timer train -s oll -c "{case_name}"' if case_name else ''
    )
    rec_norm = norms.get('recognition', {}).get('OLL')

    if rec_norm is not None and (
            step['step_recognition_percent'] > rec_norm.high
    ):
        estimated_impact = (
            (step['step_recognition_percent'] - rec_norm.high) / 100
            * step['total'] / SECOND
        )
        diagnostics.append(
            {
                'severity': DiagnosticSeverity.HIGH,
                'category': DiagnosticCategory.RECOGNITION_SLOW,
                'impact_seconds': estimated_impact,
                'location': 'OLL',
                'metric_name': 'step_recognition_percent',
                'actual_value': step['step_recognition_percent'],
                'expected_value': rec_norm,
                'description': (
                    f'OLL recognition is '
                    f'{step["step_recognition_percent"]:.1f}% of step time '
                    f'(norm {rec_norm.high:g}%).'
                ),
                'recommendation': (
                    'Drill OLL recognition with the trainer, reading the '
                    'overall pattern (dot, line, shape) at a glance. Start '
                    'identifying the case during the last F2L pair.'
                ),
                'command': oll_cmd,
            },
        )

    percent_norm = norms['percent']['OLL']
    percent_limit = percent_norm * TIMING_MEDIUM_FACTOR
    if step['total_percent'] > percent_limit:
        severity = (
            DiagnosticSeverity.HIGH
            if step['total_percent'] > percent_norm * TIMING_HIGH_FACTOR
            else DiagnosticSeverity.MEDIUM
        )
        estimated_impact = (
            (step['total_percent'] - percent_norm) / 100
            * solve.time / SECOND
        )
        diagnostics.append(
            {
                'severity': severity,
                'category': DiagnosticCategory.TIMING_DISTRIBUTION,
                'impact_seconds': estimated_impact,
                'location': 'OLL',
                'metric_name': 'total_percent',
                'actual_value': step['total_percent'],
                'expected_value': (percent_norm, percent_limit),
                'description': (
                    f'OLL took {step["total_percent"]:.1f}% of solve time '
                    f'(norm {percent_norm:g}%).'
                ),
                'recommendation': (
                    'Drill your algorithms for execution speed with the '
                    'trainer.'
                ),
                'command': oll_cmd,
            },
        )

    diagnostics.extend(
        check_step_fluency(
            'OLL',
            solve.compute_fluency(step['moves']),
            step['execution'],
            oll_cmd,
        ),
    )

    if not case_name:
        return diagnostics

    htm = step['moves_prettified'].metrics.htm
    case = get_case('OLL', case_name)
    optimal_htm = float(case.optimal_htm)
    htm_limit = (optimal_htm * 1.33) + AUF_ALLOWANCE

    if htm > htm_limit:
        extra_moves = htm - optimal_htm - AUF_ALLOWANCE
        diagnostics.append(
            {
                'severity': DiagnosticSeverity.MEDIUM,
                'category': DiagnosticCategory.EFFICIENCY_ALGORITHMS,
                'impact_seconds': extra_moves * solve.move_speed / SECOND,
                'location': 'OLL',
                'metric_name': 'htm',
                'actual_value': float(htm),
                'expected_value': (optimal_htm, htm_limit),
                'description': (
                    f'OLL used {htm} HTM (norm {optimal_htm:g} plus AUF).'
                ),
                'recommendation': algorithm_advice(case, htm),
                'command': oll_cmd,
            },
        )

    return diagnostics


def check_step_pll(
    solve: 'Solve',
    step: 'StepSummary',
) -> list[Diagnostic]:
    """
    Detect issues specific to the PLL step.

    Checks for:
    - High recognition time
    - Excessive move count
    - Excessive AUF

    Args:
        solve: Solve instance with reconstruction data
        step: Step summary for PLL

    Returns:
        List of detected PLL-specific diagnostics

    """
    diagnostics: list[Diagnostic] = []

    if not solve.method_applied:
        return diagnostics

    if step['type'] == 'skipped' or step['case'] == 'SKIP':
        return diagnostics

    norms = solve.method_applied.norms
    case_name = step['case']
    pll_cmd = (
        f'term-timer train -s pll -c "{case_name}"' if case_name else ''
    )
    rec_norm = norms.get('recognition', {}).get('PLL')

    if rec_norm is not None and (
            step['step_recognition_percent'] > rec_norm.high
    ):
        estimated_impact = (
            (step['step_recognition_percent'] - rec_norm.high) / 100
            * step['total'] / SECOND
        )
        diagnostics.append(
            {
                'severity': DiagnosticSeverity.HIGH,
                'category': DiagnosticCategory.RECOGNITION_SLOW,
                'impact_seconds': estimated_impact,
                'location': 'PLL',
                'metric_name': 'step_recognition_percent',
                'actual_value': step['step_recognition_percent'],
                'expected_value': rec_norm,
                'description': (
                    f'PLL recognition is '
                    f'{step["step_recognition_percent"]:.1f}% of step time '
                    f'(norm {rec_norm.high:g}%).'
                ),
                'recommendation': (
                    'Practice 2-side recognition (headlights, blocks, bars) '
                    'with the trainer. Read the PLL during OLL execution to '
                    'start it without hesitation.'
                ),
                'command': pll_cmd,
            },
        )

    percent_norm = norms['percent']['PLL']
    percent_limit = percent_norm * TIMING_MEDIUM_FACTOR
    if step['total_percent'] > percent_limit:
        severity = (
            DiagnosticSeverity.HIGH
            if step['total_percent'] > percent_norm * TIMING_HIGH_FACTOR
            else DiagnosticSeverity.MEDIUM
        )
        estimated_impact = (
            (step['total_percent'] - percent_norm) / 100
            * solve.time / SECOND
        )
        diagnostics.append(
            {
                'severity': severity,
                'category': DiagnosticCategory.TIMING_DISTRIBUTION,
                'impact_seconds': estimated_impact,
                'location': 'PLL',
                'metric_name': 'total_percent',
                'actual_value': step['total_percent'],
                'expected_value': (percent_norm, percent_limit),
                'description': (
                    f'PLL took {step["total_percent"]:.1f}% of solve time '
                    f'(norm {percent_norm:g}%).'
                ),
                'recommendation': (
                    'Drill your algorithms for execution speed with the '
                    'trainer.'
                ),
                'command': pll_cmd,
            },
        )

    diagnostics.extend(
        check_step_fluency(
            'PLL',
            solve.compute_fluency(step['moves']),
            step['execution'],
            pll_cmd,
        ),
    )

    if not case_name:
        return diagnostics

    htm = step['moves_prettified'].metrics.htm
    case = get_case('PLL', case_name)
    optimal_htm = float(case.optimal_htm)
    htm_limit = (optimal_htm * 1.33) + AUF_ALLOWANCE

    if htm > htm_limit:
        extra_moves = htm - optimal_htm - AUF_ALLOWANCE
        diagnostics.append(
            {
                'severity': DiagnosticSeverity.MEDIUM,
                'category': DiagnosticCategory.EFFICIENCY_ALGORITHMS,
                'impact_seconds': extra_moves * solve.move_speed / SECOND,
                'location': 'PLL',
                'metric_name': 'htm',
                'actual_value': float(htm),
                'expected_value': (optimal_htm, htm_limit),
                'description': (
                    f'PLL used {htm} HTM (norm {optimal_htm:g} plus AUF).'
                ),
                'recommendation': algorithm_advice(case, htm),
                'command': pll_cmd,
            },
        )

    total_auf = (step['aufs'][0] or 0) + (step['aufs'][1] or 0)
    if total_auf > 4:
        estimated_impact = (total_auf - 4) * solve.move_speed / SECOND
        diagnostics.append(
            {
                'severity': DiagnosticSeverity.MEDIUM,
                'category': DiagnosticCategory.AUFS_EXCESSIVE,
                'impact_seconds': estimated_impact,
                'location': 'PLL',
                'metric_name': 'aufs',
                'actual_value': float(total_auf),
                'expected_value': (0.0, 4.0),
                'description': (
                    f'PLL used {total_auf} QTM in AUF '
                    f'(pre: {step["aufs"][0] or 0}, '
                    f'post: {step["aufs"][1] or 0}).'
                ),
                'recommendation': (
                    'Learn this case from other angles with alternate '
                    'variants - a good variant choice removes most pre- '
                    'and post-AUF.'
                ),
                'command': pll_cmd,
            },
        )

    return diagnostics


def generate_solve_diagnostics(solve: 'Solve') -> list[Diagnostic]:
    """
    Generate all diagnostics for a solve at both global and step levels.

    Args:
        solve: The solve to diagnose with reconstruction data.

    Returns:
        List of all diagnostics sorted by impact.

    """
    diagnostics: list[Diagnostic] = []

    if not solve.method_applied:
        return diagnostics

    diagnostics.extend(check_global_efficiency(solve))
    diagnostics.extend(check_global_execution(solve))
    diagnostics.extend(check_global_rotation(solve))
    diagnostics.extend(check_global_recognition(solve))

    for step in solve.method_applied.summary:
        step_name = step['name']
        if 'Cross' in step_name:
            diagnostics.extend(check_step_cross(solve, step))
        elif 'F2L' in step_name and step['type'] in {'step', 'virtual'}:
            diagnostics.extend(check_step_f2l(solve, step))
        elif step_name == 'OLL':
            diagnostics.extend(check_step_oll(solve, step))
        elif step_name == 'PLL':
            diagnostics.extend(check_step_pll(solve, step))

    diagnostics.sort(key=itemgetter('impact_seconds'), reverse=True)

    return diagnostics


def group_solve_diagnostics(
    diagnostics: list[Diagnostic],
) -> list[DiagnosticGroup]:
    """
    Aggregate diagnostics by location.

    Args:
        diagnostics: Diagnostics sorted by impact.

    Returns:
        List of groups sorted by the impact of their costliest diagnostic.

    """
    groups: dict[str, DiagnosticGroup] = {}

    for diagnostic in diagnostics:
        location = diagnostic['location']
        group = groups.setdefault(
            location,
            {
                'location': location,
                'command': '',
                'impact_seconds': 0.0,
                'diagnostics': [],
            },
        )
        group['impact_seconds'] = max(
            group['impact_seconds'], diagnostic['impact_seconds'],
        )
        group['diagnostics'].append(diagnostic)
        if not group['command']:
            group['command'] = diagnostic['command']

    return sorted(
        groups.values(),
        key=itemgetter('impact_seconds'),
        reverse=True,
    )


def modal_diagnostic_severity(
    diagnostics: list[Diagnostic],
) -> DiagnosticSeverity:
    """
    Find the most frequent severity, most severe first on ties.

    Args:
        diagnostics: Occurrences of a single finding across solves.

    Returns:
        The modal severity of the occurrences.

    """
    counts = Counter(
        diagnostic['severity'] for diagnostic in diagnostics
    )

    return min(
        counts,
        key=lambda severity: (-counts[severity], SEVERITY_RANK[severity]),
    )


def typical_expected_value(
    values: list[float | tuple[float, float]],
) -> float | tuple[float, float]:
    """
    Compute the typical expected value across occurrences.

    Norms are constant for most checks, but the checks normed on a
    case optimal (OLL/PLL algorithms) vary per solve: the median keeps
    a representative target in both situations.

    Args:
        values: Expected values of a single finding across solves.

    Returns:
        The median expected value, bound by bound for ranges.

    """
    scalars = [value for value in values if isinstance(value, float)]
    if scalars:
        return median(scalars)

    pairs = [value for value in values if isinstance(value, tuple)]

    return (
        median(pair[0] for pair in pairs),
        median(pair[1] for pair in pairs),
    )


def costliest_command(
    diagnostics: list[Diagnostic],
    case_min_count: int,
) -> str:
    """
    Find what to run to work on what costs the most.

    A case seen too few times is not named: the command then trains the
    whole step, whose cases are chosen by the trainer.

    Args:
        diagnostics: Occurrences of a single finding across solves.
        case_min_count: Occurrences a case needs to be named.

    Returns:
        The command, empty when no occurrence has one.

    """
    counts: Counter[str] = Counter()
    impacts: dict[str, float] = {}
    for diagnostic in diagnostics:
        command = diagnostic['command']
        if command:
            counts[command] += 1
            impacts[command] = (
                impacts.get(command, 0.0) + diagnostic['impact_seconds']
            )

    if not counts:
        return ''

    named = [
        command for command in counts
        if CASE_OPTION not in command or counts[command] >= case_min_count
    ]
    if named:
        return max(named, key=lambda command: impacts[command])

    return next(iter(counts)).partition(CASE_OPTION)[0]


def aggregate_solve_diagnostics(
    solves_diagnostics: list[list[Diagnostic]],
    *,
    fixed_scramble: bool = False,
) -> list[DoctorFinding]:
    """
    Aggregate per-solve diagnostics into findings over a window.

    A finding merges all occurrences of a (location, category) pair
    across solves: frequency is the share of solves affected, and
    impact_per_solve the expected gain averaged over every solve of
    the window, so rare incidents weigh less than structural leaks.

    Args:
        solves_diagnostics: Diagnostics of each diagnosed solve,
            empty lists included for solves without findings.
        fixed_scramble: Every solve is on the same scramble, whose cases
            are then worth naming from the first one.

    Returns:
        Findings sorted by impact per solve.

    """
    total = len(solves_diagnostics)
    if not total:
        return []

    occurrences: dict[
        tuple[str, DiagnosticCategory], list[Diagnostic],
    ] = {}
    affected: Counter[tuple[str, DiagnosticCategory]] = Counter()
    costs: dict[tuple[str, DiagnosticCategory], list[float]] = {}

    for rank, diagnostics in enumerate(solves_diagnostics):
        for diagnostic in diagnostics:
            key = (diagnostic['location'], diagnostic['category'])
            occurrences.setdefault(key, []).append(diagnostic)
            costs.setdefault(key, [0.0] * total)[rank] += (
                diagnostic['impact_seconds']
            )
        affected.update({
            (diagnostic['location'], diagnostic['category'])
            for diagnostic in diagnostics
        })

    findings: list[DoctorFinding] = []
    for (location, category), items in occurrences.items():
        count = affected[location, category]
        severity = modal_diagnostic_severity(items)
        command = costliest_command(
            items, 1 if fixed_scramble else CASE_MIN_COUNT,
        )
        # The latest advice of the modal severity, the one given on the
        # case to train first.
        advised = [item for item in items if item['severity'] == severity]
        recommendation = next(
            (
                item['recommendation'] for item in reversed(advised)
                if item['command'] == command
            ),
            advised[-1]['recommendation'],
        )
        impacts = costs[location, category]

        finding: DoctorFinding = {
            'location': location,
            'category': category,
            'metric_name': items[0]['metric_name'],
            'severity': severity,
            'count': count,
            'frequency': count / total,
            'impact_per_solve': sum(impacts) / total,
            'impact_deviation': stdev(impacts) if total > 1 else 0.0,
            'typical_value': median(
                item['actual_value'] for item in items
            ),
            'expected_value': typical_expected_value(
                [item['expected_value'] for item in items],
            ),
            'recommendation': recommendation,
            'command': command,
        }

        # The step where the pauses fall is the one of the whole window,
        # whatever it is in the solves of the modal severity.
        breakdown: dict[str, float] = {}
        for item in items:
            for step, seconds in item.get('breakdown', {}).items():
                breakdown[step] = breakdown.get(step, 0.0) + seconds / total
        if breakdown:
            finding['breakdown'] = sort_breakdown(breakdown)
            finding['recommendation'], finding['command'] = pause_advice(
                finding['breakdown'],
            )

        findings.append(finding)

    findings.sort(key=itemgetter('impact_per_solve'), reverse=True)

    return findings


def group_doctor_findings(
    findings: list[DoctorFinding],
) -> list[DoctorFindingGroup]:
    """
    Aggregate findings by location.

    Args:
        findings: Findings sorted by impact per solve.

    Returns:
        List of groups sorted by the impact of their costliest finding.

    """
    groups: dict[str, DoctorFindingGroup] = {}

    for finding in findings:
        location = finding['location']
        group = groups.setdefault(
            location,
            {
                'location': location,
                'command': '',
                'impact_per_solve': 0.0,
                'findings': [],
            },
        )
        group['impact_per_solve'] = max(
            group['impact_per_solve'], finding['impact_per_solve'],
        )
        group['findings'].append(finding)
        if not group['command']:
            group['command'] = finding['command']

    return sorted(
        groups.values(),
        key=itemgetter('impact_per_solve'),
        reverse=True,
    )


def read_pair_times(solve: 'Solve') -> list[PairTimes]:
    """
    Read how long each pair of the F2L took, in the order they were solved.

    Args:
        solve: Solve instance with reconstruction data.

    Returns:
        The four pairs, none when some were solved together: they are not
        to be compared then.

    """
    if not solve.method_applied:
        return []

    pairs: list[PairTimes] = [
        {
            'recognition': step['recognition'] / SECOND,
            'execution': step['execution'] / SECOND,
        }
        for step in solve.method_applied.summary
        if step['type'] == 'substep' and 'F2L' in step['name']
    ]

    return pairs if len(pairs) == PAIR_COUNT else []


def find_slow_pairs(solves_pairs: list[list[PairTimes]]) -> list[SlowPair]:
    """
    Find the pairs slower than the others by more than chance explains.

    Each pair is compared to the other ones of the same solve, so that a
    slow solve does not hide the gap.

    Args:
        solves_pairs: The pairs of each solve, as ``read_pair_times`` gives
            them.

    Returns:
        The pairs standing out, the slowest first, most often none.

    """
    solves = [pairs for pairs in solves_pairs if pairs]
    if len(solves) < PAIR_MIN_SOLVES:
        return []

    slow: list[SlowPair] = []
    for phase in ('recognition', 'execution'):
        for rank in range(PAIR_COUNT):
            gaps = []
            for pairs in solves:
                times = [
                    pair['recognition'] if phase == 'recognition'
                    else pair['execution']
                    for pair in pairs
                ]
                own = times.pop(rank)
                gaps.append(own - fmean(times))
            gap = fmean(gaps)
            if gap > PAIR_ERRORS * stdev(gaps) / sqrt(len(gaps)):
                slow.append({'pair': rank + 1, 'phase': phase, 'gap': gap})

    return sorted(slow, key=itemgetter('gap'), reverse=True)
