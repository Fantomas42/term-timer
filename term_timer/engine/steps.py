"""Steps of the method, detected while the solve runs."""
from collections.abc import Sequence
from typing import TYPE_CHECKING
from typing import Any

from cubing_algs.constants import ORIENTATION_FACE_MOVES
from cubing_algs.parsing import parse_moves
from cubing_algs.transform.optimize import optimize_double_moves
from cubing_algs.vcube import VCube

from term_timer.engine.events import RecordedMove
from term_timer.engine.recording import is_rotation
from term_timer.methods import get_method_analyser
from term_timer.methods.annotations import TrackedStep
from term_timer.methods.base import FaceletAnalyser

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation


# Times of a former solve, group after group, in the order it did them
GhostSplits = tuple[tuple[int, ...], ...]


def tracked_groups(method: str) -> tuple[tuple[TrackedStep, ...], ...]:
    """
    Give the steps of a method, as they are watched.

    Args:
        method: Name of the solving method.

    Returns:
        The groups of steps, in the order they are done.

    """
    analyser = get_method_analyser(method)

    return analyser.step_groups or tuple(
        (TrackedStep(step, None),) for step in analyser.step_list
    )


class StepTracker:
    """
    Watcher of the steps a running solve goes through.

    Steps are gathered in groups done in order, the steps of one group,
    the pairs of a F2L for instance, being done in any order. A step is
    dated by the move completing it, and one move may complete several.

    A ghost is raced by position in the group, not by name: the pairs are
    done in another order from one solve to the next, so that the second
    pair races the second one, whichever they are.
    """

    def __init__(
            self,
            method: str,
            orientation: 'CubeOrientation',
            splits: GhostSplits = (),
    ) -> None:
        """
        Watch the steps of a method.

        Args:
            method: Name of the solving method.
            orientation: How the solver holds the cube, two faces.
            splits: The times of the ghost, none without one.

        """
        self.analyser = FaceletAnalyser()
        self.orientation = orientation
        self.groups = tracked_groups(method)
        self.splits = splits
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

    @property
    def ghost_split(self) -> int | None:
        """Time of the ghost at the step being done, None without one."""
        if self.group >= len(self.splits):
            return None

        splits = self.splits[self.group]
        rank = len(self.done)

        return splits[rank] if rank < len(splits) else None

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
            [
                move for move, _ in
                self.faces(moves)[self.previous_moves:]
            ],
        ).transform(optimize_double_moves).metrics.htm

        payload = {
            'name': step.label or step.name,
            'index': self.index,
            'time': elapsed,
            'delta': elapsed - self.previous_time,
            'htm': htm,
            'ghost': self.ghost_split,
        }

        self.done.add(step.name)
        self.index += 1
        self.previous_time = elapsed
        # Not the rotations: one may still be written ahead of these moves
        self.previous_moves = len(self.faces(moves))

        return payload

    @staticmethod
    def faces(moves: Sequence[RecordedMove]) -> list[RecordedMove]:
        """
        Leave the rotations out.

        Args:
            moves: Every move of the solve so far.

        Returns:
            The moves of a face.

        """
        return [entry for entry in moves if not is_rotation(entry.move)]
