"""Solve data representation, analysis, and reporting."""
import math
from collections.abc import Callable
from datetime import UTC
from datetime import datetime
from functools import cached_property
from itertools import pairwise
from pathlib import Path
from typing import Any
from typing import TypedDict
from urllib.parse import quote

from cubing_algs.algorithm import Algorithm
from cubing_algs.annotations import CubeOrientation
from cubing_algs.constants import PAUSE_CHAR
from cubing_algs.move import Move
from cubing_algs.parsing import parse_moves
from cubing_algs.transform.optimize import optimize_double_moves
from cubing_algs.transform.pause import pause_moves
from cubing_algs.transform.timing import untime_moves
from cubing_algs.transform.translate import translate_moves

from term_timer.config import CUBE_METHOD
from term_timer.config import CUBE_ORIENTATION
from term_timer.config import SERVER_CONFIG
from term_timer.config import STATS_SOLVE_METRICS
from term_timer.constants import DAILY_DIRECTORY
from term_timer.constants import DNF
from term_timer.constants import FLUENCY_EXPONENTIAL_DECAY
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.constants import PAUSE_FACTOR
from term_timer.constants import PLUS_TWO
from term_timer.constants import SECOND
from term_timer.constants import SOLVES_DIRECTORY
from term_timer.constants import SolveFlag
from term_timer.doctor import Diagnostic
from term_timer.doctor import generate_solve_diagnostics
from term_timer.formatter import fluency_tone
from term_timer.formatter import format_alg_cubing_url
from term_timer.formatter import format_cube_db_url
from term_timer.formatter import format_duration
from term_timer.formatter import format_grade
from term_timer.formatter import format_time
from term_timer.formatter import plural
from term_timer.highlights import generate_solve_highlights
from term_timer.methods import get_method_analyser
from term_timer.methods.annotations import StepSummary
from term_timer.methods.annotations import TrackedStep
from term_timer.methods.base import Analyser
from term_timer.orientation import get_orientation_faces
from term_timer.orientation import get_orientation_moves
from term_timer.transform import cancel_moves
from term_timer.transform import count_lasting_rotations
from term_timer.transform import drop_rotations
from term_timer.transform import pause_turns
from term_timer.transform import prettify_moves


class SolveDataRequired(TypedDict):
    """Required fields for solve serialization."""

    date: int
    time: int
    scramble: str


class SolveData(SolveDataRequired, total=False):
    """
    Dictionary representation of a solve for serialization.

    Required fields: date, time, scramble
    Optional fields: flag, timer, device, moves, comment
    """

    flag: SolveFlag
    timer: str
    device: str
    moves: str
    comment: str


class Solve:  # ruff: ignore[too-many-public-methods]
    """
    Represents a single speedcube solve with timing and analysis data.

    Tracks solve metadata, timing information, scramble, solution moves,
    and provides detailed analysis including step breakdowns, recognition
    times, execution metrics, and performance scoring.

    Args:
        date: Unix timestamp when the solve was performed
        time: Solve duration in nanoseconds
        scramble: Algorithm object or string representing the scramble
        flag: Optional flag ('+2', 'DNF', or empty string)
        timer: Name of the timer used (e.g., 'bluetooth', 'stackmat')
        device: Device identifier (e.g., cube model for Bluetooth)
        session: Session name for grouping solves
        solve_id: Unique identifier within the session
        cube_size: Size of the cube (2-7, default 3 for 3x3x3)
        moves: Optional solution reconstruction as a string
        comment: Optional comment about the solve
        directory: Directory the solve is stored in

    """

    def __init__(  # ruff: ignore[too-many-parameters, too-many-positional-parameters]
            self,
            date: float, time: int,
            scramble: Algorithm | str,
            flag: SolveFlag = '',
            timer: str = '',
            device: str = '',
            session: str = '',
            comment: str = '',
            solve_id: int = 0,
            cube_size: int = 3,
            moves: str | None = None,
            directory: Path = SOLVES_DIRECTORY,
    ) -> None:
        """Initialize a new Solve instance with the provided data."""
        self.date = int(date)
        self.time = int(time)
        self.flag = flag
        self.timer = timer
        self.device = device

        self.comment = comment
        self.session = session or 'default'
        self.solve_id = solve_id
        self.cube_size = cube_size
        self.directory = directory

        self.raw_moves = moves
        self.raw_scramble = scramble

        self.method_name = CUBE_METHOD
        self.orientation = CUBE_ORIENTATION
        self.disable_rotations = False

    def __getstate__(self) -> dict[str, Any]:
        """
        Return the picklable state of the solve, without its caches.

        Cached properties hold unpicklable closures (the translation
        function) and heavy analysis objects. Dropping them lets a Solve
        cross a process boundary and lets the worker recompute in
        parallel, which is the point of the pool.

        Returns:
            Mapping of the attributes set at initialization.

        """
        return {
            key: value
            for key, value in self.__dict__.items()
            if not isinstance(getattr(type(self), key, None), cached_property)
        }

    @cached_property
    def solution(self) -> Algorithm:
        """
        Parse and return the solution algorithm from raw moves.

        Returns:
            Parsed Algorithm object or empty Algorithm if no moves recorded

        """
        if self.raw_moves is None:
            return Algorithm()
        return parse_moves(self.raw_moves)

    @cached_property
    def scramble(self) -> Algorithm:
        """
        Parse and return the scramble algorithm.

        Returns:
            Parsed Algorithm object from string or existing Algorithm

        """
        if not isinstance(self.raw_scramble, Algorithm):
            return parse_moves(self.raw_scramble)
        return self.raw_scramble

    @cached_property
    def datetime(self) -> datetime:
        """
        Convert Unix timestamp to timezone-aware datetime object.

        Returns:
            UTC datetime object representing when the solve occurred

        """
        return datetime.fromtimestamp(
            self.date, tz=UTC,
        )

    @cached_property
    def final_time(self) -> int:
        """
        Calculate final time with penalties applied.

        Returns:
            Time in nanoseconds with +2 penalty added, 0 for DNF, or
            original time for clean solves

        """
        if self.flag == PLUS_TWO:
            return self.time + (2 * SECOND)
        if self.flag == DNF:
            return 0

        return self.time

    @cached_property
    def move_times(self) -> list[tuple[Move, int]]:
        """
        Extract move and timestamp pairs from the solution.

        Returns:
            List of tuples containing untimed move and its timestamp

        """
        return [(m.untimed, m.timed) for m in self.solution]

    @cached_property
    def advanced(self) -> bool:
        """
        Check if solve has move-by-move reconstruction data.

        Returns:
            True if solution moves were recorded, False otherwise

        """
        return bool(self.raw_moves)

    @cached_property
    def analysable(self) -> bool:
        """
        Check if solve is usable for reconstruction-based analysis.

        A DNF never reaches the solved state, so its method breakdown
        (cross, F2L, OLL, PLL) is partial or wrong and would pollute
        aggregated statistics and diagnostics. A +2 stays analysable:
        the cube is solved, only penalised.

        Returns:
            True if the solve has moves and is not a DNF, False
            otherwise

        """
        return self.advanced and self.flag != DNF

    @cached_property
    def orientation_faces(self) -> CubeOrientation:
        """
        Determine cube orientation for analysis.

        Returns:
            Two-character orientation string (e.g., 'DF') either from
            configuration or auto-detected from scramble and solution

        """
        if self.orientation == 'auto':
            return get_orientation_faces(self.scramble, self.solution)
        return self.orientation

    @cached_property
    def orientation_moves(self) -> Algorithm:
        """
        Convert orientation faces to rotation moves.

        Returns:
            Algorithm of cube rotations to achieve the target orientation

        """
        return get_orientation_moves(self.orientation_faces)

    @staticmethod
    def compute_tps(moves: int, time: int) -> float:
        """
        Calculate turns per second from move count and time.

        Args:
            moves: Number of moves executed
            time: Duration in nanoseconds

        Returns:
            Turns per second, or 0 if time is 0

        """
        if not time:
            return 0

        return moves / (time / SECOND)

    @staticmethod
    def compute_fluency(algorithm: Algorithm) -> int:
        """
        Calculate fluency score based on timing consistency.

        Fluency measures smoothness of execution - how consistent the timing
        is between moves. Higher scores indicate more rhythmic, fluid solving.
        A rotation is no move, only time between two of them.

        Args:
            algorithm: Algorithm with timing information (timestamps in ms)

        Returns:
            Fluency score (0-100), or 0 if ≤2 moves

        """
        algorithm = drop_rotations(algorithm)
        if len(algorithm) <= 2:
            return 0

        intervals: list[int] = [
            algorithm[i].timed - algorithm[i - 1].timed
            for i in range(1, len(algorithm))
        ]

        mean = sum(intervals) / len(intervals)
        variance = sum((x - mean) ** 2 for x in intervals) / len(intervals)
        std_dev = variance ** 0.5

        # Convert to fluency score using exponential decay
        return math.floor(100 * math.exp(FLUENCY_EXPONENTIAL_DECAY * std_dev))

    @cached_property
    def translation(self) -> Callable[[Algorithm], Algorithm]:
        """
        Cache translation function.

        Returns:
            Function making the Algorithm translation.

        """
        return translate_moves(self.orientation_moves)

    @cached_property
    def reconstruction(self) -> Algorithm:
        """
        Generate oriented and prettified solution reconstruction.

        Returns:
            Solution algorithm translated to match the orientation and
            optimized for readability

        """
        return prettify_moves(
            self.translation(self.solution),
        )

    @cached_property
    def metrics(self) -> dict[str, int]:
        """
        Count the moves of the reconstruction, in every metric.

        Returns:
            The counts, by name of metric.

        """
        return dict(self.reconstruction.metrics._asdict())

    @cached_property
    def fluency(self) -> int:
        """
        Calculate overall fluency for the solve.

        Returns:
            Fluency score (0-100), or 0 if ≤2 moves

        """
        return self.compute_fluency(
            self.translation(drop_rotations(self.solution)).transform(
                optimize_double_moves,
            ),
        )

    @cached_property
    def tps(self) -> float:
        """
        Calculate overall turns per second for the solve.

        Uses the solution QTM as the numerator to stay consistent with the
        per-step TPS (which is computed on ``step['qtm']``). A raw move count
        would diverge: it counts rotations as turns and collapses doubles to
        one, inflating or deflating the figure relative to the step bars.

        Returns:
            TPS based on the solution QTM and solve time

        """
        return self.compute_tps(self.solution.metrics.qtm, self.time)

    @cached_property
    def aufs(self) -> int:
        """
        Count total AUF moves across all steps.

        AUF (Adjust U Face) moves are pre- and post-adjustments used
        in last layer algorithms.

        Returns:
            Total number of AUF quarter turns used in the solve

        """
        if not self.method_applied:
            return 0

        return sum(
            (step['aufs'][0] or 0) + (step['aufs'][1] or 0)
            for step in self.method_applied.summary
            if step['type'] != 'virtual'
        )

    @cached_property
    def all_missed_moves(self) -> int:
        """
        Calculate total missed move optimization opportunities.

        Returns:
            Number of extra QTM that could have been avoided with optimal
            execution throughout the entire solve

        """
        return self.missed_moves(drop_rotations(self.solution))

    @cached_property
    def step_missed_moves(self) -> int:
        """
        Calculate missed moves within individual solve steps.

        Returns:
            Number of extra QTM from inefficient execution within each
            step (excludes transitions between steps)

        """
        if not self.method_applied:
            return 0

        return sum(
            self.missed_moves(drop_rotations(step['moves']))
            for step in self.method_applied.summary
            if step['type'] != 'virtual'
        )

    @cached_property
    def step_pauses(self) -> int:
        """
        Count pauses that occurred within individual solve steps.

        Returns:
            Number of hesitations detected within step execution based on
            timing threshold

        """
        if not self.method_applied:
            return 0

        return sum(
            self.pauses(step['moves'])
            for step in self.method_applied.summary
            if step['type'] != 'virtual'
        )

    @cached_property
    def step_pause_times(self) -> dict[str, float]:
        """
        Measure time lost in pauses within each step.

        Returns:
            Nanoseconds lost beyond the average move speed, by name of
            step, the steps without a pause included

        """
        if not self.method_applied:
            return {}

        return {
            step['name']: self.pause_time(step['moves'])
            for step in self.method_applied.summary
            if step['type'] != 'virtual'
        }

    @cached_property
    def step_pause_time(self) -> float:
        """
        Measure time lost in pauses within individual solve steps.

        Returns:
            Nanoseconds lost beyond the average move speed in pauses
            detected within step execution

        """
        return sum(self.step_pause_times.values(), 0.0)

    @cached_property
    def all_pause_time(self) -> float:
        """
        Measure total time lost in pauses over the entire solve.

        Returns:
            Nanoseconds lost beyond the average move speed in all pauses
            detected in the solution

        """
        return self.pause_time(self.solution)

    @cached_property
    def recognition_pause_time(self) -> float:
        """
        Measure time lost in pauses between solve steps.

        Returns:
            Nanoseconds lost in pauses occurring at step transitions
            (total pauses minus execution pauses)

        """
        return self.all_pause_time - self.step_pause_time

    @cached_property
    def execution_pauses(self) -> int:
        """
        Count pauses during algorithm execution.

        Returns:
            Number of pauses within step execution (alias for step_pauses)

        """
        return self.step_pauses

    @cached_property
    def execution_pause_time(self) -> float:
        """
        Measure time lost in pauses during algorithm execution.

        Returns:
            Nanoseconds lost in step execution pauses (alias for
            step_pause_time)

        """
        return self.step_pause_time

    @cached_property
    def execution_missed_moves(self) -> int:
        """
        Count missed moves during step execution.

        Returns:
            Number of inefficient moves within steps (alias for
            step_missed_moves)

        """
        return self.step_missed_moves

    @cached_property
    def transition_missed_moves(self) -> int:
        """
        Calculate missed moves during transitions between steps.

        Returns:
            Number of extra QTM from inefficient transitions, calculated
            as total missed moves minus within-step missed moves

        """
        return self.all_missed_moves - self.step_missed_moves

    @cached_property
    def transition_overheads(self) -> dict[int, int]:
        """
        Localize transition overhead at each step boundary.

        Transition overhead is the redundancy that only appears when two
        consecutive steps are concatenated (e.g. the last moves of OLL
        undoing the first moves of PLL), which neither step can detect on
        its own. The sum of all boundaries equals transition_missed_moves.

        Returns:
            Mapping from a step's index in method_applied.summary to the
            extra QTM lost at the boundary with the previous executed step.
            The overhead is keyed on the following step, so it can be
            displayed under the step the transition leads into. Only
            boundaries with a non-zero overhead are included.

        """
        if not self.method_applied:
            return {}

        executed = [
            (index, step)
            for index, step in enumerate(self.method_applied.summary)
            if step['type'] not in {'virtual', 'skipped'} and step['moves']
        ]

        overheads: dict[int, int] = {}
        for (_, current), (following_index, following) in pairwise(executed):
            combined = parse_moves(
                list(current['moves']) + list(following['moves']),
            )
            overhead = (
                self.missed_moves(drop_rotations(combined))
                - self.missed_moves(drop_rotations(current['moves']))
                - self.missed_moves(drop_rotations(following['moves']))
            )
            if overhead:
                overheads[following_index] = overhead

        return overheads

    @cached_property
    def method_analyser(self) -> type[Analyser]:
        """
        The analyser class for the configured solving method.

        Returns:
            Analyser subclass (e.g., CFOPAnalyser) for the method

        """
        return get_method_analyser(
            self.method_name,
        )

    @cached_property
    def method_applied(self) -> Analyser | None:
        """
        Apply method analysis to the solve.

        Returns:
            Analyser instance with step-by-step breakdown, or None if
            no reconstruction data available

        """
        if not self.advanced:
            return None

        return self.method_analyser(
            self.scramble,
            self.solution,
            self.orientation_faces,
            self.orientation_moves,
            disable_rotations=self.disable_rotations,
        )

    def ghost_splits(
            self,
            groups: tuple[tuple[TrackedStep, ...], ...],
    ) -> tuple[tuple[int, ...], ...]:
        """
        List the cumulative checkpoint times in ns of each tracked group.

        The split of a step is the time of its last move which
        mirrors how the live stopwatch measures ``elapsed_time`` from the
        solve start rather than summing per-step totals. Splits are
        returned per group and sorted chronologically, because the steps
        inside a group are cube slots (``F2L 1`` is the FR pair) whose
        solving order changes from one solve to the next: the n-th
        checkpoint of a live group must race the n-th checkpoint of the
        ghost's group, not the same slot solved at another moment.
        Groups themselves stay aligned by ordinal, so Cross / OLL / PLL
        keep facing each other. A skipped step (present in the summary
        with empty ``times``) inherits the previous checkpoint time, so
        its group completes "instantly". A tracked step the ghost's
        summary does not name at all (e.g. an ``XXXXCross`` ghost against
        a tracked ``Cross``) is omitted, so the extra live checkpoint
        simply races without a delta rather than against a bogus one.

        Args:
            groups: The tracked step groups the live stopwatch emits
                checkpoints for.

        Returns:
            One ascending tuple of cumulative ns per tracked group, empty
            when the solve carries no reconstruction.

        """
        if not self.method_applied:
            return ()

        summaries = {
            step['name']: step
            for step in self.method_applied.summary
        }

        splits: list[tuple[int, ...]] = []
        previous = 0
        for group in groups:
            group_splits: list[int] = []
            for tracked in group:
                step = summaries.get(tracked.name)
                if step is None:
                    continue
                if step['times']:
                    previous = int(step['times'][-1] * MS_TO_NS_FACTOR)
                group_splits.append(previous)
            splits.append(tuple(sorted(group_splits)))

        return tuple(splits)

    @cached_property
    def recognition_time(self) -> int:
        """
        Calculate total time spent recognizing cases.

        Returns:
            Recognition time in nanoseconds across all steps

        """
        if not self.method_applied:
            return 0

        return sum(
            step['recognition']
            for step in self.method_applied.summary
            if step['type'] != 'virtual'
        )

    @cached_property
    def execution_time(self) -> int:
        """
        Calculate total time spent executing algorithms.

        Returns:
            Execution time in nanoseconds across all steps

        """
        if not self.method_applied:
            return 0

        return sum(
            step['execution']
            for step in self.method_applied.summary
            if step['type'] != 'virtual'
        )

    @cached_property
    def recognition_percent(self) -> float:
        """
        Calculate percent time spent recognizing algorithms.

        Returns:
            Execution percent across all steps

        """
        return 100.0 - self.execution_percent

    @cached_property
    def execution_percent(self) -> float:
        """
        Calculate percent time spent executing algorithms.

        Use last move timestamp to avoid rounding issue
        between milliseconds and nanoseconds.

        Returns:
            Execution percent across all steps, the whole of it when all
            the moves share one date

        """
        moves = drop_rotations(self.solution)
        if not moves or not moves[-1].timed:
            return 100.0

        return (
            self.execution_time
            / MS_TO_NS_FACTOR
            / moves[-1].timed
            * 100.0
        )

    @cached_property
    def recorded_count(self) -> int:
        """
        Count the moves recorded, a rotation being none.

        Returns:
            Number of moves

        """
        return len(drop_rotations(self.solution))

    @cached_property
    def move_speed(self) -> float:
        """
        Calculate average time per move during execution.

        Returns:
            Average nanoseconds per move in the solution, 0 without a move

        """
        if not self.recorded_count:
            return 0.0

        return self.execution_time / self.recorded_count

    @cached_property
    def pause_threshold(self) -> float:
        """
        Calculate minimum duration to detect a pause.

        Returns:
            Threshold in nanoseconds based on average move speed

        """
        return self.move_speed * PAUSE_FACTOR

    @cached_property
    def pause_speed(self) -> int:
        """
        Tell the speed pauses are looked for with, between two moves.

        Returns:
            Average milliseconds per move, at least one: moves sharing one
            date have no speed

        """
        return max(1, int(self.move_speed / MS_TO_NS_FACTOR))

    @cached_property
    def report_parts(self) -> list[tuple[str, str]]:
        """
        Sum up how the solve was turned.

        Returns:
            Each figure and the name of its style, none without the moves.

        """
        if not self.advanced:
            return []

        grade = format_grade(self.score or 0.0)
        missed = self.all_missed_moves
        pauses = self.execution_pauses

        parts = [
            *(
                (f'{ self.metrics[metric] } { metric.upper() }', metric)
                for metric in STATS_SOLVE_METRICS
            ),
            (f'{ self.tps:.2f} TPS', 'tps'),
            (f'{ missed } missed QTM', 'exec-overhead') if missed
            else ('No missed move', 'success'),
            (plural(pauses, 'pause'), 'caution') if pauses
            else ('No pause', 'success'),
        ]
        if self.fluency > 0:
            parts.append(
                (f'{ self.fluency }% fluency', fluency_tone(self.fluency)),
            )
        if self.rotations:
            parts.append((plural(self.rotations, 'rotation'), 'caution'))
        parts.append((f'Grade { grade }', f'grade_{ grade.lower() }'))

        return parts

    def reconstruction_step_text(
            self,
            step: StepSummary,
            *,
            multiple: bool = False,
    ) -> str:
        """
        Format a single step's moves as plain text with pauses.

        Args:
            step: Step summary containing moves and metadata
            multiple: If True, show multiple pause characters per pause

        Returns:
            Plain text string with moves and pause markers

        """
        if not step['moves']:
            return ''

        source_paused = step['moves_humanized'].transform(
            pause_turns(
                self.pause_speed,
                PAUSE_FACTOR,
                multiple=multiple,
            ),
            untime_moves,
            optimize_double_moves,
        )

        post = 0
        if self.pause_threshold:
            post = int(step['post_pause'] / self.pause_threshold)
        if post:
            source_paused += f' { PAUSE_CHAR }' * (
                post if multiple else 1
            )

        return str(source_paused)

    @cached_property
    def method_text(self) -> str:
        """
        Generate complete plain text reconstruction.

        Returns:
            Multi-line text reconstruction with all steps, case info,
            timing, and move counts

        """
        return self.method_text_builder(multiple=True)

    def method_text_builder(self, *, multiple: bool) -> str:  # ruff: ignore[complex-structure]
        """
        Build plain text reconstruction with configurable pause display.

        Args:
            multiple: If True, show multiple pause characters per pause

        Returns:
            Multi-line text reconstruction of the solve

        """
        recons = ''

        if not self.advanced or not self.method_applied:
            return recons

        if self.orientation_moves:
            recons += (
                f'{ self.orientation_moves!s } '
                f'// Orientation ({ self.orientation_faces })\n'
            )

        step: StepSummary
        for step in self.method_applied.summary:
            if step['type'] == 'virtual':
                continue

            if step['type'] == 'skipped':
                recons += f'// { step["name"] } SKIPPED\n'
                continue

            detail_list = []
            if step['case_infos']:
                detail_list = [', '.join(step['case_infos'])]

            if step['case']:
                detail_list.insert(0, step['case'])

            details = ''
            if detail_list:
                details = f' ({ " ".join(detail_list) })'

            aufs = ''
            if step['aufs'][0]:
                aufs += f'Pre-AUF: +{ step["aufs"][0] } '
            if step['aufs'][1]:
                aufs += f'Post-AUF: +{ step["aufs"][1] } '
            aufs = aufs.strip()

            moves = self.reconstruction_step_text(
                step, multiple=multiple,
            )
            recons += (
                f'{ moves } // '
                f'{ step["name"] }{ details } '
                f'Reco: { format_duration(step["recognition"]) }s '
                f'Exec: { format_duration(step["execution"]) }s '
                f'HTM: { step["moves_prettified"].metrics.htm } '
                f'{ aufs }\n'
            )

        return recons

    @cached_property
    def highlight_texts(self) -> list[str]:
        """
        Look for what went well.

        Returns:
            One sentence per success.

        """
        return generate_solve_highlights(self)

    @cached_property
    def diagnostic_items(self) -> list[Diagnostic]:
        """
        Look for what went wrong.

        Returns:
            The diagnostics, the worst first.

        """
        return generate_solve_diagnostics(self)

    @staticmethod
    def missed_moves_pair(algorithm: Algorithm) -> tuple[Algorithm, Algorithm]:
        """
        Generate original and optimized algorithm pair.

        Args:
            algorithm: Original algorithm to optimize, as the solver sees
                it; the moves of the cube go without their rotations,
                which do not change the name of its faces

        Returns:
            Tuple of (original algorithm, compressed algorithm with
            inefficiencies removed)

        """
        return algorithm, cancel_moves(algorithm)

    @staticmethod
    def missed_moves(algorithm: Algorithm) -> int:
        """
        Count inefficient moves that could have been optimized.

        Args:
            algorithm: Algorithm to analyze, as for missed_moves_pair

        Returns:
            Number of extra QTM from do-undo sequences, triple moves, etc.

        """
        source, compressed = Solve.missed_moves_pair(algorithm)

        return source.metrics.qtm - compressed.metrics.qtm

    def pauses(self, algorithm: Algorithm) -> int:
        """
        Detect execution pauses based on timing gaps.

        A rotation is a part of the gap between the two moves around it.

        Args:
            algorithm: Algorithm with timing information

        Returns:
            Number of pauses detected where time between moves exceeds
            the threshold

        """
        algorithm = drop_rotations(algorithm)
        if not algorithm:
            return 0

        pauses = 0
        threshold = self.pause_threshold / MS_TO_NS_FACTOR
        previous_time = algorithm[0].timed

        for move in algorithm:
            time = move.timed
            if time - previous_time > threshold:
                pauses += 1

            previous_time = time

        return pauses

    def pause_time(self, algorithm: Algorithm) -> float:
        """
        Measure time lost in execution pauses, rotations included.

        Args:
            algorithm: Algorithm with timing information

        Returns:
            Nanoseconds lost beyond the average move speed in gaps
            exceeding the pause threshold

        """
        algorithm = drop_rotations(algorithm)
        if not algorithm:
            return 0.0

        lost = 0.0
        threshold = self.pause_threshold / MS_TO_NS_FACTOR
        move_speed = self.move_speed / MS_TO_NS_FACTOR
        previous_time = algorithm[0].timed

        for move in algorithm:
            time = move.timed
            gap = time - previous_time
            if gap > threshold:
                lost += gap - move_speed

            previous_time = time

        return lost * MS_TO_NS_FACTOR

    @cached_property
    def rotations(self) -> int:
        """
        Count the cube rotations of the solve.

        Every one is in the moves. A look around the cube is not counted,
        nor what precedes the first move.

        Returns:
            Number of rotations done between two moves, and kept.

        """
        if not self.advanced:
            return 0

        return count_lasting_rotations(self.solution)

    @cached_property
    def score(self) -> float | None:
        """
        Calculate overall solve quality score.

        Combines method analysis score with time bonus and execution
        penalties for missed moves, pauses, and rotations.

        Returns:
            Score from 0.0 to 20.0, or None if method not analyzed

        """
        if not self.method_applied:
            return None

        bonus = max((30 - (self.time / SECOND)) / 5, 0)
        malus = 0.0
        malus += self.execution_missed_moves
        malus += self.transition_missed_moves * 0.5
        malus += self.execution_pauses * 0.2
        malus += self.rotations * 0.1

        final_score = self.method_applied.score - malus + bonus

        return min(max(0.0, final_score), 20.0)

    @cached_property
    def link_alg_cubing(self) -> str:
        """
        Generate alg.cubing.net URL for solve visualization.

        Returns:
            URL with scramble and reconstruction for alg.cubing.net

        """
        date = self.datetime.astimezone().strftime('%Y-%m-%d %H:%M')

        return format_alg_cubing_url(
            f'Solve { date } : { format_time(self.time) }'.replace(' ', '%20'),
            str(self.scramble),
            self.method_text,
        )

    @cached_property
    def link_cube_db(self) -> str:
        """
        Generate CubeDB URL for solve visualization.

        Returns:
            URL with scramble and reconstruction for CubeDB

        """
        date = self.datetime.astimezone().strftime('%Y-%m-%d %H:%M')

        return format_cube_db_url(
            f'Solve { date } : { format_time(self.time) }'.replace(' ', '%20'),
            str(self.scramble),
            self.method_text,
        )

    @cached_property
    def link_term_timer(self) -> str:
        """
        Generate URL for local Term Timer web interface.

        Returns:
            Local HTTP URL to view this solve in the web interface,
            the session percent-encoded: the URL goes into the parameter
            of a Rich link tag, which a ``]`` of the name would close

        """
        domain = SERVER_CONFIG.get('domain', 'localhost')
        port = SERVER_CONFIG.get('port', 8333)
        prefix = '/daily' if self.directory == DAILY_DIRECTORY else ''

        return (
            f'http://{ domain }:{ port }{ prefix }'
            f'/{ self.cube_size }/{ quote(self.session, safe="") }'
            f'/{ self.solve_id }/'
        )

    @cached_property
    def reconstruction_steps_timing(self) -> list[tuple[int, int, Move]]:
        """
        Generate timing data for reconstruction playback.

        Returns:
            List of (start_time, end_time, move) tuples for animated
            visualization of the solve

        """
        if not self.advanced or not self.method_applied:
            return []

        speed = self.move_speed / MS_TO_NS_FACTOR

        timing: list[tuple[int, int, Move]] = []
        orientation_offset = 0

        for move in self.orientation_moves:
            time = int(speed * (1.6 if move.is_double else 1))
            timing.append(
                (
                    orientation_offset,
                    orientation_offset + time,
                    move,
                ),
            )
            orientation_offset += time

        previous_time = orientation_offset

        full_algo = ''
        step: StepSummary
        for step in self.method_applied.summary:
            if step['type'] == 'virtual':
                continue
            full_algo += str(step['moves_humanized'])

        moves = parse_moves(full_algo).transform(
            pause_moves(
                self.pause_speed,
                PAUSE_FACTOR,
                multiple=False,
            ),
            optimize_double_moves,
        )

        for move in moves:
            time = int(move.timed + orientation_offset + speed)
            starting = max(
                int(time - (speed * (1.6 if move.is_double else 1))),
                previous_time,
            )
            if timing and time - previous_time < 10:
                time = timing[-1][1]
                starting = timing[-1][0]

            timing.append(
                (
                    starting,
                    time,
                    move.untimed,
                ),
            )
            previous_time = time

        return timing

    @property
    def as_save(self) -> SolveData:
        """
        Convert solve to dictionary for JSON serialization.

        Returns:
            Dictionary with solve data ready for saving to file.
            Only includes non-empty optional fields to reduce file size.

        """
        data: SolveData = {
            'date': self.date,
            'time': self.time,
            'scramble': str(self.scramble),
        }

        if self.flag:
            data['flag'] = self.flag

        if self.timer:
            data['timer'] = self.timer

        if self.device:
            data['device'] = self.device

        if self.raw_moves:
            data['moves'] = self.raw_moves

        if self.comment:
            data['comment'] = self.comment

        return data

    def __str__(self) -> str:
        """
        Return formatted string of solve time and flag.

        Returns:
            Formatted solve time with optional flag suffix

        """
        return f'{ format_time(self.time) }{ self.flag }'
