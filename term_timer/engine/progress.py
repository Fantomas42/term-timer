"""Progress of a scramble being applied on the cube."""
from collections.abc import Callable
from enum import StrEnum
from typing import Any

from cubing_algs.algorithm import Algorithm
from cubing_algs.move import Move
from cubing_algs.transform.rotation import remove_rotations
from cubing_algs.transform.size import compress_moves
from cubing_algs.transform.timing import untime_moves

from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.transform import humanize_moves


class Status(StrEnum):
    """How the moves applied so far compare to the scramble."""

    ON_TRACK = 'on_track'
    WRONG_DIRECTION = 'wrong_direction'
    WRONG_FACE = 'wrong_face'
    COMPLETE = 'complete'


class ScrambleProgress:
    """Moves applied so far, compared to the scramble shown."""

    def __init__(
            self,
            expected: Algorithm,
            reorient: Callable[[Algorithm], Algorithm],
    ) -> None:
        """
        Start with nothing applied.

        Args:
            expected: The scramble, in the frame of the solver.
            reorient: Translation from the frame of the cube to the one
                of the solver.

        """
        self.expected = expected
        self.reorient = reorient
        self.applied = Algorithm()
        # Every move made, those of a false start included
        self.turned = Algorithm()

    def follow(self, move: Move) -> bool:
        """
        Add a move to the ones applied.

        A rotation before the first move says nothing of the scramble,
        and moves undoing each other bring back to the start.

        Args:
            move: The timed move, as the cube reports it.

        Returns:
            False when the move does not count.

        """
        if not self.applied and move.is_rotation_move:
            return False

        self.applied.append(move)
        if not move.is_rotation_move:
            self.turned.append(move)

        if not self.applied.transform(compress_moves, remove_rotations):
            self.applied = Algorithm()

        return True

    def matched(self, applied: Algorithm) -> int:
        """
        Count the moves applied matching the scramble, from its start.

        Args:
            applied: The moves applied, in the frame of the solver.

        Returns:
            The rank of the first move that differs.

        """
        count = 0
        for move, expected in zip(applied, self.expected, strict=False):
            if move != expected:
                break
            count += 1

        return count

    def status(self, applied: Algorithm, done: int) -> Status:
        """
        Tell how the moves applied stand.

        Only the last move may be on the right face in the wrong
        direction: going on past a mistake is another one. The first
        half of a double move is on its way, hence on track.

        Args:
            applied: The moves applied, in the frame of the solver.
            done: How many of them match the scramble.

        Returns:
            The status of an incomplete scramble.

        """
        if done == len(applied):
            return Status.ON_TRACK

        if done < len(applied) - 1 or done >= len(self.expected):
            return Status.WRONG_FACE

        expected = self.expected[done]
        if expected[0] != applied[done][0]:
            return Status.WRONG_FACE

        if expected.is_double:
            return Status.ON_TRACK

        return Status.WRONG_DIRECTION

    def measure(self) -> dict[str, int]:
        """
        Measure the scramble, from its first move to its last one.

        Returns:
            Its time in nanoseconds and the quarter turns made, nothing
            when no time went by.

        """
        if not self.turned:
            return {}

        time = self.turned[-1].timed - self.turned[0].timed
        if time <= 0:
            return {}

        return {
            'time': time * MS_TO_NS_FACTOR,
            'qtm': self.turned.metrics.qtm,
        }

    def report(self, *, complete: bool) -> dict[str, Any]:
        """
        Describe the progress to the clients.

        Args:
            complete: Whether the cube reached the scrambled state,
                whatever the path it took.

        Returns:
            The payload of the progress event.

        """
        total = len(self.expected)
        applied = self.reorient(
            self.applied.transform(
                humanize_moves,
                compress_moves,
                untime_moves,
            ),
        )
        done = total if complete else self.matched(applied)

        return {
            'applied': str(applied),
            'next': str(self.expected[done]) if done < total else '',
            'done': done,
            'total': total,
            'status': (
                Status.COMPLETE if complete else self.status(applied, done)
            ),
            **(self.measure() if complete else {}),
        }
