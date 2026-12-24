"""Cube visualization and scramble display utilities."""
from cubing_algs.algorithm import Algorithm
from cubing_algs.annotations import CubeOrientation
from cubing_algs.vcube import VCube

from term_timer.config import CUBE_ORIENTATION
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import current_theme
from term_timer.interface.screens.scramble import draw_scrambled


def print_cube_scrambled(
        cube: VCube,
        orientation: CubeOrientation,
        scramble: Algorithm,
) -> None:
    """
    Display a cube visualization with scramble information.

    The share of the cube moved by the scramble is at its end.

    Args:
        cube: The VCube object containing the current cube state in facelet
            string format.
        orientation: Two-character string specifying the cube orientation
            for display (e.g., 'UF' for Up-Front).
        scramble: Algorithm object representing the scramble sequence applied
            to the cube.

    """
    if orientation == 'auto':
        orientation = CUBE_ORIENTATION

    SCREEN.show(draw_scrambled(
        cube, scramble, orientation, current_theme(), SCREEN.width,
    ))
