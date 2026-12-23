"""Orientation the solver holds the cube in."""
from functools import cached_property
from typing import TYPE_CHECKING

from cubing_algs.algorithm import Algorithm

from term_timer.orientation import get_orientation_moves

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation


class Orienter:
    """Mixin holding the orientation of the cube."""

    def __init__(self) -> None:
        """Initialize cube orientation with empty orientation faces."""
        super().__init__()

        self.orientation_faces: CubeOrientation = ''

    @cached_property
    def cube_orientation_moves(self) -> Algorithm:
        """Get the orientation moves for the current cube orientation."""
        return get_orientation_moves(self.orientation_faces)
