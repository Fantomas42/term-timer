"""Decisions taken on the cube itself: two opposite moves, or a flip."""
from collections.abc import Callable
from typing import Final
from typing import NamedTuple

from cubing_algs.algorithm import Algorithm
from cubing_algs.constants import OPPOSITE_FACES
from cubing_algs.move import Move

from term_timer.constants import SECOND
from term_timer.engine.events import Verdict
from term_timer.transform import humanize_moves_unsecured


class Decision(NamedTuple):
    """What a gesture decides of a pending attempt."""

    verdict: Verdict
    closing: bool


GESTURES: Final[dict[str, Decision]] = {
    'U': Decision(Verdict.SAVE, closing=False),
    'R': Decision(Verdict.SAVE, closing=False),
    'F': Decision(Verdict.SAVE, closing=False),
    'L': Decision(Verdict.SAVE, closing=False),
    'B': Decision(Verdict.SAVE, closing=False),
    'D': Decision(Verdict.SAVE, closing=True),
    'M': Decision(Verdict.DISCARD, closing=False),
    'S': Decision(Verdict.DISCARD, closing=False),
    'E': Decision(Verdict.DISCARD, closing=True),
}


# The cube turned upside down and back, seen by its gyroscope. A quick quarter
# turn and back, or a tilt, happen by themselves between two solves
FLIP: Final = Decision(Verdict.SAVE, closing=False)

# Longest flip: the three recorded took 0.95 s at most, and the fastest one
# nobody meant 2.1 s
FLIP_TIME: Final = 12 * SECOND // 10


class GestureReader:
    """Reader of the moves made while a decision is waited for."""

    def __init__(
            self,
            reorient: Callable[[Algorithm], Algorithm],
            held: Algorithm | None = None,
            hold: str = '',
    ) -> None:
        """
        Start with no move read.

        Args:
            reorient: Translation from the frame of the cube to the one
                of the solver, the one gestures are named in.
            held: The rotations leading from the usual hold to the one
                of the cube, in its frame, None when it is the usual one.
            hold: That hold, its faces above and in front.

        """
        self.reorient = reorient
        self.moves = reorient(held or Algorithm())
        # The holds since the last move of a face, each with its date
        self.holds: list[tuple[int, str]] = [(0, hold)]

    def read(self, move: Move) -> Decision | None:
        """
        Read one more move.

        Args:
            move: The timed move, as the cube reports it.

        Returns:
            The decision the last two moves stand for, if any.

        """
        self.moves += self.reorient(Algorithm([move]))
        if not move.is_rotation_move:
            del self.holds[:-1]

        if len(self.moves) < 2:
            return None

        moves = self.moves.transform(humanize_moves_unsecured)
        if len(moves) < 2:
            return None

        last, before = moves[-1].untimed, moves[-2].untimed
        if last.base_move != before.base_move or last == before:
            return None

        return GESTURES.get(last.base_move)

    def turn(self, hold: str, clock: int) -> Decision | None:
        """
        Read a rotation of the whole cube.

        Args:
            hold: How the cube is held then.
            clock: Since when, on the clock of the source.

        Returns:
            The decision, if the cube was just turned upside down and back.

        """
        self.holds.append((clock, hold))

        flipped = False
        for index in range(len(self.holds) - 2, 0, -1):
            left, seen = self.holds[index]
            if clock - left > FLIP_TIME:
                break
            flipped = flipped or seen[0] == OPPOSITE_FACES[hold[0]]
            if self.holds[index - 1][1] == hold:
                return FLIP if flipped else None

        return None
