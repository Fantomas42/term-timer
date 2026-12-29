"""Decisions taken on the cube itself, with two moves undoing each other."""
from collections.abc import Callable
from typing import Final
from typing import NamedTuple

from cubing_algs.algorithm import Algorithm
from cubing_algs.move import Move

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


class GestureReader:
    """Reader of the moves made while a decision is waited for."""

    def __init__(
            self,
            reorient: Callable[[Algorithm], Algorithm],
            held: Algorithm | None = None,
    ) -> None:
        """
        Start with no move read.

        Args:
            reorient: Translation from the frame of the cube to the one
                of the solver, the one gestures are named in.
            held: The rotations leading from the usual hold to the one
                of the cube, in its frame, None when it is the usual one.

        """
        self.reorient = reorient
        self.moves = reorient(held or Algorithm())

    def read(self, move: Move) -> Decision | None:
        """
        Read one more move.

        Args:
            move: The timed move, as the cube reports it.

        Returns:
            The decision the last two moves stand for, if any.

        """
        self.moves += self.reorient(Algorithm([move]))

        if len(self.moves) < 2:
            return None

        moves = self.moves.transform(humanize_moves_unsecured)
        if len(moves) < 2:
            return None

        last, before = moves[-1].untimed, moves[-2].untimed
        if last.base_move != before.base_move or last == before:
            return None

        return GESTURES.get(last.base_move)
