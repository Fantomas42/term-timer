"""Steps of the method, detected while the solve runs."""
from collections.abc import Sequence
from typing import TYPE_CHECKING
from typing import Any

from cubing_algs.constants import ORIENTATION_FACE_MOVES
from cubing_algs.parsing import parse_moves
from cubing_algs.transform.optimize import optimize_double_moves
from cubing_algs.vcube import VCube

from term_timer.engine.events import RecordedMove
from term_timer.methods import get_method_analyser
from term_timer.methods.annotations import TrackedStep
from term_timer.methods.base import FaceletAnalyser

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation


class StepTracker:
    """
    Watcher of the steps a running solve goes through.

    Steps are gathered in groups done in order, the steps of one group,
    the pairs of a F2L for instance, being done in any order. A step is
    dated by the move completing it, and one move may complete several.
    """

    def __init__(self, method: str, orientation: 'CubeOrientation') -> None:
        """
        Watch the steps of a method.

        Args:
            method: Name of the solving method.
            orientation: How the solver holds the cube, two faces.

        """
        analyser = get_method_analyser(method)

        self.analyser = FaceletAnalyser()
        self.orientation = orientation
        self.groups: tuple[tuple[TrackedStep, ...], ...] = (
            analyser.step_groups or tuple(
                (TrackedStep(step, None),)
                for step in analyser.step_list
            )
        )
        self.group = 0
        self.done: set[str] = set()
        self.index = 0
        self.previous_time = 0
        self.previous_moves = 0

    def follow(
            self,
            facelets: str,
            moves: Sequence[RecordedMove],
            elapsed: int,
    ) -> list[dict[str, Any]]:
        """
        Look for the steps the last move completed.

        Args:
            facelets: State of the cube after the move.
            moves: Every move of the solve, the last one included.
            elapsed: Time of the move, from the start of the solve.

        Returns:
            One payload per step completed, in the order of the method.

        """
        if self.group >= len(self.groups):
            return []

        cube = VCube(facelets, size=3, check=False)
        if turn := ORIENTATION_FACE_MOVES[self.orientation]:
            cube.rotate(turn)
        oriented = cube.state

        steps: list[dict[str, Any]] = []

        while self.group < len(self.groups):
            group = self.groups[self.group]

            for step in group:
                if step.name in self.done or not self.analyser.check_step(
                        step.name, oriented, self.orientation,
                ):
                    continue

                steps.append(self.complete(step, moves, elapsed))

            if len(self.done) < len(group):
                break

            self.group += 1
            self.done = set()

        return steps

    def complete(
            self,
            step: TrackedStep,
            moves: Sequence[RecordedMove],
            elapsed: int,
    ) -> dict[str, Any]:
        """
        Mark a step as done and describe it.

        Args:
            step: The step just completed.
            moves: Every move of the solve so far.
            elapsed: Time of the last move.

        Returns:
            The payload of the step event.

        """
        htm = parse_moves(
            [move for move, _ in moves[self.previous_moves:]],
        ).transform(optimize_double_moves).metrics.htm

        payload = {
            'name': step.label or step.name,
            'index': self.index,
            'time': elapsed,
            'delta': elapsed - self.previous_time,
            'htm': htm,
            'ghost': None,
        }

        self.done.add(step.name)
        self.index += 1
        self.previous_time = elapsed
        self.previous_moves = len(moves)

        return payload
