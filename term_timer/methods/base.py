"""Base classes for solving method analysis and step detection."""
from bisect import bisect_left
from bisect import bisect_right
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Mapping
from functools import cached_property
from functools import lru_cache
from typing import Any
from typing import ClassVar
from typing import Final
from typing import Self
from typing import cast

from cubing_algs.algorithm import Algorithm
from cubing_algs.annotations import CubeFacelets
from cubing_algs.annotations import CubeMask
from cubing_algs.annotations import CubeOrientation
from cubing_algs.constants import AUF_CHAR
from cubing_algs.constants import DEFAULT_CUBE_SIZE
from cubing_algs.constants import ORIENTATION_FACE_MOVES
from cubing_algs.masks import CENTERS_MASK
from cubing_algs.masks import CROSS_BOTTOM_MASK
from cubing_algs.masks import F2L_BL_MASK
from cubing_algs.masks import F2L_BR_MASK
from cubing_algs.masks import F2L_FL_MASK
from cubing_algs.masks import F2L_FR_MASK
from cubing_algs.masks import F2L_MASK
from cubing_algs.masks import FULL_MASK
from cubing_algs.masks import L1_MASK
from cubing_algs.masks import OLL_MASK
from cubing_algs.masks import union_masks
from cubing_algs.move import Move
from cubing_algs.parsing import parse_moves
from cubing_algs.transform.auf import remove_auf_moves
from cubing_algs.transform.rotation import remove_rotations
from cubing_algs.transform.translate import translate_moves
from cubing_algs.transform.trim import is_trim_target
from cubing_algs.vcube import VCube

from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.methods.annotations import AufCounts
from term_timer.methods.annotations import AufFlags
from term_timer.methods.annotations import CaseMaskInfo
from term_timer.methods.annotations import EncodedMask
from term_timer.methods.annotations import MethodNorms
from term_timer.methods.annotations import NormRange
from term_timer.methods.annotations import StepConfig
from term_timer.methods.annotations import StepInfo
from term_timer.methods.annotations import StepSummary
from term_timer.methods.annotations import TrackedStep
from term_timer.methods.masks import CASES_MASKS
from term_timer.methods.masks.encoders import facelets_masked
from term_timer.transform import drop_rotations
from term_timer.transform import ends_with_rotation
from term_timer.transform import follow_face
from term_timer.transform import humanize_moves_unsecured
from term_timer.transform import prettify_moves
from term_timer.triggers import DEFAULT_TRIGGERS

CROSS_CENTER_MASK: Final = union_masks(CROSS_BOTTOM_MASK, CENTERS_MASK)


def find_auf_faces(step: StepSummary) -> tuple[str, str]:
    """
    Tell how the solver sees the layer of the AUFs, at both ends of a step.

    It is above, unless the cube is held another way: the first move and the
    last one tell it, being AUFs as soon as one is counted. A virtual step
    counts those of its substeps, which are anywhere.

    Args:
        step: The step.

    Returns:
        The face of the hold the step opens with, then of the last one.

    """
    seen = step['moves_reoriented']
    moves = drop_rotations(seen)
    pre_auf, post_auf = step['aufs']
    whole = step['type'] == 'virtual'

    # Both are named from the hold the step opens with
    first = last = AUF_CHAR
    if pre_auf and not whole:
        first = moves[0].base_move
    if post_auf and not whole:
        last = moves[-1].base_move
    for move in seen:
        if move.is_rotation_move:
            last = follow_face(last, str(move.untimed))

    return first, last


def trim_layer(
        moves: list[Move], face: str, *, back: bool = False,
) -> list[Move]:
    """
    Take out the moves of a layer opening an algorithm.

    Args:
        moves: The moves, as the solver sees them.
        face: The layer, as it is seen ahead of them.
        back: Whether the moves are told from the last one.

    Returns:
        The rotations met, then the moves from the first one of another
        layer.

    """
    kept: list[Move] = []
    for index, move in enumerate(moves):
        if move.is_rotation_move:
            face = follow_face(face, str(move.untimed), back=back)
            kept.append(move)
        elif not is_trim_target(move, face):
            return kept + moves[index:]

    return kept


def trim_aufs(step: StepSummary, algorithm: Algorithm) -> Algorithm:
    """
    Take the AUFs out of the moves of a step, its rotations being kept.

    Args:
        step: The step.
        algorithm: Its moves as the solver sees them, however written.

    Returns:
        What solves the case.

    """
    faces = find_auf_faces(step)
    if not algorithm.has_rotations and faces == (AUF_CHAR, AUF_CHAR):
        return algorithm.transform(remove_auf_moves)

    moves = list(algorithm)
    # Not counted is unknown, unlike none
    if step['aufs'][0] != 0:
        moves = trim_layer(moves, faces[0])
    if step['aufs'][1] != 0:
        moves = trim_layer(moves[::-1], faces[1], back=True)[::-1]

    return Algorithm(moves)


STEPS_CONFIG: Final[dict[str, StepConfig]] = {
    'Cross': {
        'mask': CROSS_CENTER_MASK,
    },
    'FL': {  # LBL first layer (whole first layer solved)
        'mask': union_masks(CENTERS_MASK, L1_MASK),
        'triggers': DEFAULT_TRIGGERS,
    },
    'SL': {  # LBL second layer (first two layers solved)
        'mask': union_masks(CENTERS_MASK, F2L_MASK),
        'triggers': DEFAULT_TRIGGERS,
    },
    'F2L': {
        'mask': union_masks(CENTERS_MASK, F2L_MASK),
        'triggers': DEFAULT_TRIGGERS,
    },
    'F2L 1': {  # FR Pair
        'mask': union_masks(CROSS_CENTER_MASK, F2L_FR_MASK),
        'triggers': DEFAULT_TRIGGERS,
    },
    'F2L 2': {  # FL Pair
        'mask': union_masks(CROSS_CENTER_MASK, F2L_FL_MASK),
        'triggers': DEFAULT_TRIGGERS,
    },
    'F2L 3': {  # BR Pair
        'mask': union_masks(CROSS_CENTER_MASK, F2L_BR_MASK),
        'triggers': DEFAULT_TRIGGERS,
    },
    'F2L 4': {  # BL Pair
        'mask': union_masks(CROSS_CENTER_MASK, F2L_BL_MASK),
        'triggers': DEFAULT_TRIGGERS,
    },
    'OLL': {
        'mask': union_masks(OLL_MASK, F2L_MASK),
        'triggers': DEFAULT_TRIGGERS,
        'optimizers': [trim_aufs],
    },
    'PLL': {
        'mask': FULL_MASK,
        'triggers': DEFAULT_TRIGGERS,
        'optimizers': [trim_aufs],
    },
    'LL': {
        'mask': FULL_MASK,
        'triggers': DEFAULT_TRIGGERS,
        'optimizers': [trim_aufs],
    },
    'RAW': {
        'mask': FULL_MASK,
        'triggers': DEFAULT_TRIGGERS,
    },
}


class FaceletAnalyser:
    """
    Analyzes cube state based on facelet representation.

    Provides methods to reorient cube states, check step completion, and
    identify solving method cases based on facelet patterns.
    """

    @staticmethod
    def get_step_case(
            step: str,
            facelets: CubeFacelets,
            encoder: Callable[[CubeFacelets], EncodedMask],
    ) -> str:
        """
        Identify the solving case for a given step based on facelets.

        Reorients the cube state and encodes it to match against known
        case patterns for the specified solving step.

        Args:
            step: Name of the solving step (e.g., 'OLL', 'PLL').
            facelets: Current 54-character facelet string.
            encoder: Function that encodes facelet string into case key.

        Returns:
            Case name if found in database, empty string otherwise.

        """
        encoded = encoder(facelets)

        case_mask: CaseMaskInfo | None = CASES_MASKS[step].get(encoded)
        if case_mask:
            return case_mask['case']

        return ''

    @staticmethod
    @lru_cache
    def matching_mask(
            step: str,
            orientation_faces: CubeOrientation,
    ) -> tuple[CubeFacelets, CubeMask]:
        """
        Return facelets masked and mask for checking step.

        Use lru_cache to optimize repetitive calls.

        Args:
            step: Name of the solving step to check.
            orientation_faces: Orientation of the cube.

        Returns:
            The matching mask and the mask oriented.

        """
        mask = get_step_config(step, 'mask')

        cube = VCube(
            size=DEFAULT_CUBE_SIZE,
        )
        cube.rotate(ORIENTATION_FACE_MOVES[orientation_faces])

        matching_mask = facelets_masked(
            cube.state,
            mask,
        )

        return matching_mask, mask

    def check_step(
            self, step: str,
            facelets: CubeFacelets,
            orientation_faces: CubeOrientation = 'UF',
    ) -> bool:
        """
        Verify if a solving step has been completed.

        Compares the current cube state against the expected state for
        step completion using the step's configured facelet mask.

        Args:
            step: Name of the solving step to check.
            facelets: Current 54-character facelet string.
            orientation_faces: Cube orientation to check.

        Returns:
            True if step is completed, False otherwise.

        """
        matching_mask, mask = self.matching_mask(step, orientation_faces)

        return matching_mask == facelets_masked(
            facelets, mask,
        )


class Analyser(FaceletAnalyser):
    """
    Analyzes solve performance by breaking it into method-specific steps.

    Processes scramble and solution sequences to identify step boundaries,
    calculate timing metrics, recognize cases, and generate comprehensive
    solve statistics for training and analysis.

    Attributes:
        name: Human-readable name of the solving method.
        step_list: Ordered tuple of step names in the solving sequence.
        norms: Performance benchmarks for normalizing metrics.
        aufs: Configuration for AUF (adjustment U face) detection per step.
        aggregate: Aggregation rules for combining step statistics.

    """

    name = ''
    step_list: tuple[str, ...] = ()
    step_groups: tuple[tuple[TrackedStep, ...], ...] = ()
    norms: ClassVar[MethodNorms] = {
        'moves': {},
        'percent': {},
        'recognition': {},
        'execution': {},
        'solve': {
            'recognition': NormRange(0.0, 0.0),
            'execution': NormRange(0.0, 0.0),
        },
    }
    aufs: ClassVar[dict[str, AufFlags]] = {}
    aggregate: ClassVar[dict[str, str]] = {}

    def __init__(
            self,
            scramble: Algorithm,
            solution: Algorithm,
            orientation_faces: CubeOrientation,
            orientation_moves: Algorithm,
            *,
            disable_rotations: bool,
    ) -> None:
        """
        Initialize analyser with solve data and orientation.

        Args:
            scramble: Algorithm used to scramble the cube.
            solution: Complete algorithm sequence solving the scramble.
            orientation_faces: Two-character bottom/front face orientation.
            orientation_moves: Rotation moves to achieve target orientation.
            disable_rotations: Disable rotations on analyse.

        """
        self.scramble = scramble
        self.solution = solution

        if disable_rotations and self.solution.has_rotations:
            self.solution = self.solution.transform(
                remove_rotations,
            )

        self.orientation_faces = orientation_faces
        self.orientation_moves = orientation_moves

        self.translation = translate_moves(self.orientation_moves)
        self.scramble_oriented = self.translation(self.scramble)
        self.solution_oriented = self.translation(self.solution)

        # Places of the moves in the solution, a rotation being none
        self.turns = [
            index for index, move in enumerate(self.solution)
            if not move.is_rotation_move
        ]
        self.duration = self.measure(self.turns)[0]

        self.steps = self.split_steps()
        self.summary = self.summarize()

    @classmethod
    def told(cls, summary: list[StepSummary], score: float) -> Self:
        """
        Make an analyser of what another one found.

        It knows the steps and the score, not the moves they come from:
        nothing is analysed again.

        Args:
            summary: The steps.
            score: The score of the method.

        Returns:
            The analyser.

        """
        analyser = cls.__new__(cls)
        analyser.summary = summary
        # Where the cached property looks first
        vars(analyser)['score'] = score

        return analyser

    def get_solution_move_time(self, index: int) -> int:
        """
        Get the timestamp of a move in the solution sequence.

        Args:
            index: Zero-based position of the move in the solution.

        Returns:
            Timestamp in milliseconds for the specified move.

        """
        return self.solution[index].timed

    def split_steps(self) -> dict[str, StepInfo]:
        """
        Divide the solution into distinct solving method steps.

        Simulates cube execution move-by-move, detecting step completion
        by checking facelet patterns. Associates each move with its
        corresponding step and captures the cube state at transitions.

        Returns:
            Dictionary mapping step names to their move indices, case info,
            and facelet states at step start.

        """
        cube = VCube(size=3)
        facelets = cube.rotate(self.scramble_oriented)

        steps: dict[str, StepInfo] = {}
        progress = 0
        case_infos: list[str] = []
        step_moves: list[int] = []

        for move_index, move in enumerate(self.solution_oriented):
            current_progress, current_case_infos = self.compute_progress(
                cube.state, progress,
            )

            # Done with the last face, but the slice is not without it
            if current_progress > progress and self.closes_move(
                    step_moves, move_index,
            ):
                step_moves.append(move_index)
                continue

            if current_progress > progress:
                step_name = self.step_list[current_progress - 1]
                cleaned_case_infos = sorted(
                    set(current_case_infos) - set(case_infos),
                )

                steps[step_name] = {
                    'moves': step_moves.copy(),
                    'increment': current_progress - progress,
                    'case_infos': cleaned_case_infos,
                    'facelets': facelets,
                }
                step_moves = []
                facelets = cube.state
                progress = current_progress
                case_infos.extend(cleaned_case_infos)

            step_moves.append(move_index)
            if move.is_face_move:
                cube.rotate(move.untimed)

        step_name = self.step_list[progress]
        steps[step_name] = {
            'moves': step_moves.copy(),
            'increment': 1,
            'case_infos': [],
            'facelets': facelets,
        }

        return steps

    def closes_move(self, step_moves: list[int], index: int) -> bool:
        """
        Tell whether a rotation is the end of the move ahead of it.

        Args:
            step_moves: The moves of the step so far.
            index: The one coming next.

        Returns:
            True for the rotation of a slice, or of a wide move.

        """
        if not step_moves or not self.solution_oriented[index].is_rotation_move:
            return False

        return ends_with_rotation(self.see([*step_moves[-2:], index]))

    def see(self, indexes: list[int]) -> Algorithm:
        """
        Read moves from the hold the rotations before them led to.

        Args:
            indexes: Their places in the solution, following each other.

        Returns:
            The moves as the solver sees them, but for the rotations among
            them, whose effect is left to be read.

        """
        turned = translate_moves(Algorithm(
            move.untimed for move in self.solution_oriented[:indexes[0]]
            if move.is_rotation_move
        ))
        moves = Algorithm(self.solution_oriented[i] for i in indexes)

        return Algorithm(
            # A rotation is always told as the solver does it
            move if move.is_rotation_move else seen
            for move, seen in zip(moves, turned(moves), strict=True)
        )

    def compute_progress(
            self,
            facelets: CubeFacelets,
            progress: int,
    ) -> tuple[int, list[str]]:
        """
        Calculate solve progress and identify cases at current state.

        Must be implemented by subclasses to define method-specific logic
        for detecting which steps have been completed and what cases are
        present in the current cube state.

        Args:
            facelets: Current 54-character facelet string.
            progress: Number of steps completed so far.

        Returns:
            Tuple of (new progress count, list of detected case names).

        Raises:
            NotImplementedError: Must be overridden by subclass.

        """
        raise NotImplementedError

    def percent(self, time: float) -> float:
        """
        Tell the part of the solve some time is.

        Args:
            time: The time, in nanoseconds.

        Returns:
            The percentage, 0 when all the moves share one date.

        """
        return (time / self.duration) * 100 if self.duration else 0.0

    def measure(self, indexes: list[int]) -> tuple[int, int, int]:
        """
        Measure some moves, from the first one to the last one.

        A rotation is time between two moves: it belongs to what is spent
        before the move following it.

        Args:
            indexes: The places of the moves in the solution, following
                each other, without the rotations.

        Returns:
            The time spent on them, since the move before them, and up to the
            move after them, in nanoseconds; all 0 without a move.

        """
        if not indexes:
            return 0, 0, 0

        first = self.get_solution_move_time(indexes[0])
        last = self.get_solution_move_time(indexes[-1])
        before = bisect_left(self.turns, indexes[0])
        after = bisect_right(self.turns, indexes[-1])

        ante = (
            self.get_solution_move_time(self.turns[before - 1])
            if before else 0
        )
        post = (
            self.get_solution_move_time(self.turns[after])
            if after < len(self.turns) else 0
        )

        return (
            (last - first) * MS_TO_NS_FACTOR,
            (first - ante) * MS_TO_NS_FACTOR,
            max((post - last) * MS_TO_NS_FACTOR, 0),
        )

    def summarize(self) -> list[StepSummary]:
        """
        Generate comprehensive statistics for each step in the solve.

        Calculates timing metrics (execution, recognition, pauses), move
        transformations (reoriented, humanized, prettified), percentage
        breakdowns, and AUF detection for all detected steps.

        Returns:
            List of step summaries with timing and analysis data.

        """
        summary: list[StepSummary] = []

        for step in self.step_list:
            if step not in self.steps:
                continue

            info = self.steps[step]
            step_moves = info['moves']

            if not step_moves:
                continue

            moves = parse_moves([self.solution[i] for i in step_moves])
            times = [float(self.get_solution_move_time(i)) for i in step_moves]

            turns = [
                index for index in step_moves
                if not self.solution[index].is_rotation_move
            ]
            execution, recognition, post_pause = self.measure(turns)
            total = execution + recognition

            reorientation = self.see(step_moves)
            humanization = humanize_moves_unsecured(reorientation)
            prettyfication = prettify_moves(humanization)

            aufs = self.get_aufs(step, moves)

            summary.append(
                {
                    'type': 'step',
                    'name': step,
                    'moves': moves,
                    'moves_reoriented': reorientation,
                    'moves_humanized': humanization,
                    'moves_prettified': prettyfication,
                    'times': times,
                    'index': step_moves,
                    'qtm': len(turns),
                    'total': total,
                    'execution': execution,
                    'recognition': recognition,
                    'post_pause': post_pause,
                    'aufs': aufs,
                    'total_percent': self.percent(total),
                    'execution_percent': self.percent(execution),
                    'recognition_percent': self.percent(recognition),
                    'step_execution_percent': (
                        (execution / total) * 100 if total > 0 else 100.0
                    ),
                    'step_recognition_percent': (
                        (recognition / total) * 100 if total > 0 else 0.0
                    ),
                    'increment': info['increment'],
                    'case': '',
                    'case_infos': info['case_infos'],
                    'facelets': info['facelets'],
                },
            )

        self.correct_summary(summary)

        return summary

    def get_aufs(self, name: str, moves: Algorithm) -> AufCounts:
        """
        Detect pre-AUF and post-AUF moves for a step's algorithm.

        AUF (Adjustment U Face) moves are U-layer rotations before or
        after the main algorithm. Detection is configured per step.

        Args:
            name: Step name to check AUF configuration for.
            moves: Algorithm sequence to analyze.

        Returns:
            AufCounts with pre-AUF and post-AUF counts (None if not checked).

        """
        moves = drop_rotations(moves)
        pre_auf, post_auf = None, None
        pre, post = self.aufs.get(name, AufFlags(pre=False, post=False))

        if pre and len(moves.metrics.generators) > 1:
            pre_auf = self.get_auf(moves, 'pre')

        if post:
            post_auf = self.get_auf(moves, 'post')

        return AufCounts(pre_auf, post_auf)

    def get_auf(self, moves: Algorithm, mode: str) -> int:
        """
        Count consecutive U-face moves at the start or end of algorithm.

        Args:
            moves: Algorithm sequence to analyze.
            mode: Either 'pre' for start or 'post' for end of sequence.

        Returns:
            Number of consecutive U-face moves found in QTM.

        """
        auf_move = self.orientation_faces[0]
        auf = 0

        moves_iter: Iterable[Move] = (
            reversed(moves)
            if mode == 'post' else moves
        )

        for move in moves_iter:
            if move[0] == auf_move:
                auf += 1
            else:
                break

        return auf

    def correct_summary(self, summary: list[StepSummary]) -> None:
        """
        Apply method-specific corrections to step summaries.

        Hook for subclasses to adjust summary data based on specific
        solving method requirements. Default implementation does nothing.

        Args:
            summary: List of step summaries to potentially modify in-place.

        """

    @staticmethod
    def create_skipped_summary(name: str) -> StepSummary:
        """
        Create a skipped StepSummary.

        Args:
            name: Name of the step skipped.

        Returns:
            StepSummary with skipped data.

        """
        return {
            'type': 'skipped',
            'name': name,
            'moves': Algorithm(),
            'moves_reoriented': Algorithm(),
            'moves_humanized': Algorithm(),
            'moves_prettified': Algorithm(),
            'times': [],
            'index': [],
            'qtm': 0,
            'total': 0,
            'execution': 0,
            'recognition': 0,
            'post_pause': 0,
            'aufs': AufCounts(None, None),
            'total_percent': 0,
            'execution_percent': 0,
            'recognition_percent': 0,
            'step_execution_percent': 0,
            'step_recognition_percent': 0,
            'increment': 0,
            'case': 'SKIP',
            'case_infos': [],
            'facelets': '',
        }

    def normalize_value(self, metric: str, name: str, value: float,  # ruff: ignore[too-many-return-statements]
                        default: str, *, threshold: float = 1.2) -> str:
        """
        Normalize a metric value against benchmark thresholds.

        Compares the value to configured norms and returns a status
        indicating performance level (success, caution, or warning).

        Args:
            metric: Metric category (e.g., 'tps', 'execution').
            name: Specific metric name within category.
            value: Measured value to normalize.
            default: Default status if no norm is configured.
            threshold: Multiplier for warning threshold (default 1.2).

        Returns:
            Performance status: 'success', 'caution', 'warning', or default.

        """
        category = cast(
            'Mapping[str, float | NormRange]',
            self.norms.get(metric, {}),
        )
        norm = category.get(name)
        if norm is None:
            return default

        if isinstance(norm, NormRange):
            threshold_down, threshold_up = norm

            if threshold_down <= value <= threshold_up:
                return 'success'

            if (
                    value < threshold_down * (2 - threshold)
                    or value > threshold_up * threshold
            ):
                return 'warning'

            return 'caution'

        if value <= norm:
            return 'success'

        if value >= norm * threshold:
            return 'warning'

        return 'caution'

    @cached_property
    def score(self) -> float:
        """
        Calculates overall solve quality score.

        Returns:
            Numerical score representing solve quality (default 20).

        """
        return 20


def get_step_config(step_name: str, value: str, default: Any = None) -> Any:  # ruff: ignore[any-type]
    """
    Retrieve configuration value for a solving step.

    Args:
        step_name: Name of the step (e.g., 'Cross', 'OLL', 'F2L 1').
        value: Configuration key to retrieve (e.g., 'mask', 'triggers').
        default: Value to return if step or key not found.

    Returns:
        Configuration value if found, otherwise default value.

    """
    return STEPS_CONFIG.get(step_name, {}).get(value, default)
