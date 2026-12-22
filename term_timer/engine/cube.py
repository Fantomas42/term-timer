"""The cube of the source, followed move by move."""
from cubing_algs.move import Move
from cubing_algs.vcube import VCube


class FollowedCube:
    """
    State of a cube nobody can look at, rebuilt from what it reports.

    A cube reports its moves in its own frame whatever the way it is
    held, so its state is kept in that frame, the one it gives itself:
    turning the whole cube changes nothing to it.
    """

    def __init__(self, facelets: str) -> None:
        """
        Start from the state the cube is in.

        A state no cube can be in is refused by the virtual cube.

        Args:
            facelets: The 54 facelets of the cube.

        """
        self.cube = VCube(facelets, size=3)

    @property
    def facelets(self) -> str:
        """State of the cube as it is now."""
        return self.cube.state

    @property
    def is_solved(self) -> bool:
        """Tell whether the cube is solved."""
        return self.cube.is_solved

    def follow(self, move: str) -> None:
        """
        Apply a move the cube went through, a rotation being none.

        Args:
            move: The move, as the cube reports it.

        """
        turn = Move(move)

        if not turn.is_rotation_move:
            self.cube.rotate(turn)

    def reached(self, facelets: str) -> bool:
        """
        Tell whether the cube is in a given state, however it is held.

        Args:
            facelets: The state to compare the cube to.

        Returns:
            True when only a rotation of the whole cube separates them.

        """
        target = VCube(facelets, size=3, check=False)

        return self.cube.is_equal(target, strict=False)
