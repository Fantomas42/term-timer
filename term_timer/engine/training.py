"""Rules of a training, whose goal is one step of a method."""
from typing import TYPE_CHECKING
from typing import Any
from typing import Final
from typing import NamedTuple

from cubing_algs.algorithm import Algorithm
from cubing_algs.constants import DEFAULT_CUBE_SIZE
from cubing_algs.constants import ORIENTATION_FACE_MOVES
from cubing_algs.move import Move
from cubing_algs.transform.size import compress_moves
from cubing_algs.vcube import VCube

from term_timer.annotations import TrainingCase
from term_timer.constants import CROSS_CASE
from term_timer.constants import DNF
from term_timer.constants import EASY_CROSS_CASE
from term_timer.constants import LL_CASE
from term_timer.constants import X_CROSS_CASE
from term_timer.engine.events import Verdict
from term_timer.engine.session import SessionEngine
from term_timer.engine.session import SessionOptions
from term_timer.methods.base import FaceletAnalyser

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation

METHOD: Final = 'CFOP'

# The four ratings of FSRS, from Again to Easy
RATINGS: Final = (1, 2, 3, 4)

# Turns of the last layer around a solution, none being tried first
AUF_TURNS: Final = ('', 'U', "U'", 'U2')


class StepDef(NamedTuple):
    """
    Definition of a training step.

    Attributes:
        step_code: Name of the step for the analysis.
        printer_mode: How the cube is drawn.
        display_name: How the step is called.
        training_case: The only case of a step having no collection of
            cases, which FSRS has nothing to do with.

    """

    step_code: str
    printer_mode: str
    display_name: str
    training_case: TrainingCase | None = None

    @property
    def label(self) -> str:
        """Name of the step, its method included."""
        return f'{ METHOD }/{ self.display_name }'


STEP_CONFIGS: Final[dict[str, StepDef]] = {
    'cross': StepDef(
        'Cross', 'cross', 'Cross',
        TrainingCase(CROSS_CASE, []),
    ),
    'xcross': StepDef(
        'Cross', 'cross', 'X-Cross',
        TrainingCase(X_CROSS_CASE, []),
    ),
    'ecross': StepDef(
        'Cross', 'cross', 'Easy Cross',
        TrainingCase(EASY_CROSS_CASE, []),
    ),
    'll': StepDef(
        'PLL', 'll', 'LL',
        TrainingCase(LL_CASE, []),
    ),
    'oll': StepDef('OLL', 'oll', 'OLL'),
    'pll': StepDef('PLL', 'pll', 'PLL'),
    'f2l': StepDef('F2L', 'f2l', 'F2L'),
    'af2l': StepDef('F2L', 'af2l', 'Advanced F2L'),
}


def step_is_completed(
        step: str, facelets: str, orientation: 'CubeOrientation',
) -> bool:
    """
    Check whether a cube state completes a training step.

    Args:
        step: The step trained.
        facelets: The cube state to judge, in the cube frame.
        orientation: How the solver holds the cube, two faces.

    Returns:
        True if the step is solved on that state, False otherwise.

    """
    return FaceletAnalyser().check_step(
        STEP_CONFIGS[step].step_code,
        cube_in_hand(facelets, orientation).state, orientation,
    )


def cube_in_hand(facelets: str, orientation: 'CubeOrientation') -> VCube:
    """
    Build the cube as the solver sees it.

    Args:
        facelets: The cube state, in the cube frame.
        orientation: How the solver holds the cube, two faces.

    Returns:
        The cube, turned the way it is held.

    """
    cube = VCube(facelets, size=DEFAULT_CUBE_SIZE, check=False)

    orientation_moves = ORIENTATION_FACE_MOVES[orientation]
    if orientation_moves:
        cube.rotate(orientation_moves)

    return cube


def compute_pre_auf(
        step: str,
        facelets: str,
        orientation: 'CubeOrientation',
        solution: Algorithm,
) -> Move | None:
    """
    Find the pre-AUF that lets the solution complete the step.

    Tries each U-face rotation before the solution and returns the
    first one that solves the training step from the state of the case,
    whatever turn of the U face is still to be done after it: that one
    belongs to the execution, and asks for no pre-AUF. How the solution
    leaves the cube held does not matter either.

    Args:
        step: The step trained.
        facelets: The state of the case, in the cube frame.
        orientation: How the solver holds the cube, two faces.
        solution: The solution of the case, as the solver does it.

    Returns:
        The pre-AUF move, or None when no rotation is needed.

    """
    cube = cube_in_hand(facelets, orientation)

    analyser = FaceletAnalyser()
    step_code = STEP_CONFIGS[step].step_code

    for pre_auf in AUF_TURNS:
        turned = cube.copy()
        turned.rotate(pre_auf)
        turned.rotate(solution)
        held = turned.oriented_copy(orientation)

        for post_auf in AUF_TURNS:
            finished = held.copy()
            finished.rotate(post_auf)

            if analyser.check_step(step_code, finished.state, orientation):
                return Move(pre_auf) if pre_auf else None

    return None


def build_reference_solution(
        step: str,
        facelets: str,
        orientation: 'CubeOrientation',
        solution: Algorithm,
) -> Algorithm:
    """
    Build the reference solution of an attempt, with its pre-AUF.

    It matches what the cube must actually perform from the state of the
    case, however the cube got there. This is the reference the FSRS
    rater compares the execution against to detect forcing.

    Args:
        step: The step trained.
        facelets: The state of the case, in the cube frame.
        orientation: How the solver holds the cube, two faces.
        solution: The solution of the case, left untouched.

    Returns:
        The pre-AUF merged into the solution, or the solution unchanged
        when no pre-AUF is needed, or an empty Algorithm when no solution
        is available.

    """
    if not solution:
        return Algorithm()

    pre_auf = compute_pre_auf(step, facelets, orientation, solution)
    if pre_auf is None:
        return solution

    merged_head = compress_moves(Algorithm([pre_auf, solution[0]]))
    return Algorithm([*merged_head, *solution[1:]])


class TrainingEngine(SessionEngine):
    """
    Rules of a training session.

    An attempt starts and stops as a solve does, on the step trained
    instead of the solved cube. The host says which case the scramble it
    draws is about, by setting ``solution`` before ``prepare``: it stays
    the one of a scramble coming back.
    """

    def __init__(
            self, options: SessionOptions, step: str, *, rated: bool,
    ) -> None:
        """
        Build a session, not opened yet.

        Args:
            options: What changes the rules.
            step: The step trained.
            rated: Whether the attempts are rated.

        """
        super().__init__(options)

        self.step = step
        self.rated = rated
        # Solution of the case under way, and the one that fits how its
        # scramble is applied
        self.solution = Algorithm()
        self.reference = Algorithm()

    @property
    def at_goal(self) -> bool:
        """Tell whether the step is done on the cube."""
        return self.cube is not None and step_is_completed(
            self.step, self.cube.facelets, self.options.orientation,
        )

    @property
    def deciding(self) -> bool:
        """
        Tell whether the attempt that stopped waits for a decision.

        A failed one leaves nothing behind but its rating: without it,
        there is nothing to decide of.
        """
        return super().deciding and (self.rated or not self.failed)

    @property
    def failed(self) -> bool:
        """Tell whether the attempt stopped before its goal."""
        return self.result.flag == DNF

    @property
    def ratings(self) -> list[int]:
        """Ratings the pending attempt takes, a failure being Again."""
        return [*RATINGS] if self.rated and not self.failed else []

    @property
    def verdicts(self) -> list[str]:
        """Decisions the pending attempt takes."""
        return [str(verdict) for verdict in (
            Verdict.SAVE, Verdict.DISCARD, Verdict.RETRY,
        )]

    def starting_cube(self) -> VCube:
        """
        Build the cube the scramble is applied on.

        Returns:
            The one of the source when its step is done, whatever the
            state of the rest of it, a solved one otherwise.

        """
        if self.cube is not None and self.at_goal:
            return VCube(
                self.cube.facelets, size=DEFAULT_CUBE_SIZE, check=False,
            )

        return super().starting_cube()

    def scramble_details(self) -> dict[str, Any]:
        """
        Tell what goes with a scramble.

        Returns:
            The solution of its case, empty when it has none.

        """
        self.reference = build_reference_solution(
            self.step, self.current.facelets, self.options.orientation,
            self.solution,
        )

        return {'case': {'solution': str(self.reference)}}
