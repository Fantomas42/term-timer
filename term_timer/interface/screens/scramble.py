"""A cube scrambled, and how much it is."""
from typing import NamedTuple

from cubing_algs.algorithm import Algorithm
from cubing_algs.annotations import CubeOrientation
from cubing_algs.vcube import VCube
from rich.text import Text

from term_timer.formatter import format_float
from term_timer.interface.design.bricks.cube import cube
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme


class Scrambling(NamedTuple):
    """What a scramble does to a cube."""

    # Share of the facelets moved, as 93.75%
    share: str
    edges_oriented: bool


def scrambling(scramble: Algorithm, size: int) -> Scrambling:
    """
    Measure a scramble.

    Args:
        scramble: The scramble.
        size: Size of the cube.

    Returns:
        How much of the cube it moves, and whether it leaves the edges
        oriented.

    """
    impacts = scramble.impacts(size)
    patterns = impacts.cubies_patterns

    return Scrambling(
        f'{ format_float(impacts.facelets_scrambled_percent * 100) }%',
        bool(patterns and 'EO_COMPLETE' in patterns.orientation),
    )


def draw_scrambled(
        state: VCube,
        scramble: Algorithm,
        orientation: CubeOrientation,
        theme: TerminalTheme,
        width: int,
) -> list[Text]:
    """
    Draw a cube scrambled, and how much it is at its end.

    Args:
        state: The cube, scrambled.
        scramble: Its scramble.
        orientation: How the cube is held.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    share, edges_oriented = scrambling(scramble, state.size)
    note = paint(theme, (hold(share), 'bold scrambled'))
    if edges_oriented:
        note = paint(theme, note, ' ', ('EO', 'bold eo'))

    return cube(state, width, orientation=orientation, note=note)
