"""Cube: the drawing of cubing_algs, as lines a frame can hold."""
from functools import lru_cache
from typing import Final
from typing import NamedTuple

from cubing_algs.annotations import CubeOrientation
from cubing_algs.vcube import VCube
from rich.text import Text

from term_timer.config import CUBE_EFFECT
from term_timer.config import CUBE_LINEAR
from term_timer.config import CUBE_PALETTE
from term_timer.config import CUBE_STYLE
from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import as_text
from term_timer.interface.design.bricks.text import release
from term_timer.interface.design.bricks.text import wrap

# Columns of a facelet, as cubing_algs draws it
FACELET: Final = 3


class CubeLook(NamedTuple):
    """How to draw a cube, the ``[cube]`` of the user by default."""

    linear: bool = CUBE_LINEAR
    palette: str = CUBE_PALETTE
    effect: str = CUBE_EFFECT
    style: str = CUBE_STYLE


CUBE_LOOK: Final = CubeLook()


@lru_cache(maxsize=16)
def decode(drawing: str) -> tuple[Text, ...]:
    """
    Read the terminal codes of a drawing, by far the slowest part of it.

    Args:
        drawing: What cubing_algs would have printed.

    Returns:
        Its lines, shared: they are copied before being changed.

    """
    return tuple(Text.from_ansi(drawing).split('\n'))


def cube(  # ruff: ignore[too-many-parameters]
        state: VCube,
        width: int,
        *,
        orientation: CubeOrientation = '',
        mode: str = '',
        note: Content = '',
        look: CubeLook = CUBE_LOOK,
) -> list[Text]:
    """
    Draw a cube, its faces one under the other when there is no room.

    Its colours are those of the palette of the cube, not of the theme.

    Args:
        state: The cube.
        width: Columns available.
        orientation: How the cube is held, as cubing_algs writes it.
        mode: Step the cube is drawn for, which has a layout of its own.
        note: Text at the end of the last line, under it if it is too long.
        look: Layout, palette, effect and style.

    Returns:
        The lines, none wider than asked.

    """
    def draw(layout: str) -> list[Text]:
        drawing = state.display(
            mode=mode, layout=layout, orientation=orientation,
            palette=look.palette, effect=look.effect, style=look.style,
        )
        return [line.copy() for line in decode(drawing)]

    end = as_text(note)
    linear = look.linear and not mode
    lines = [] if linear else draw('')
    if linear or max(line.cell_len for line in lines) > width:
        lines = stack(draw('linear'), state.size, width, end.cell_len)

    if end:
        if (
                '\n' not in end.plain
                and lines[-1].cell_len + 1 + end.cell_len <= width
        ):
            lines[-1] = Text.assemble(lines[-1], ' ', end)
        else:
            lines.extend(wrap(end, width))

    return [release(line) for line in lines]


def stack(
        rows: list[Text],
        size: int,
        width: int,
        reserved: int,
) -> list[Text]:
    """
    Lay the faces of a linear cube out, six, three or two a line.

    Args:
        rows: The drawing, its faces side by side.
        size: Size of the cube.
        width: Columns available.
        reserved: Columns the note needs next to the six faces: without
            them, it is written next to the faces of the second line.

    Returns:
        The lines, an empty one between two rows of faces.

    """
    step = size * FACELET + 1
    if reserved:
        reserved += 1
    count = next(
        (
            faces for faces in (6, 3, 2)
            if faces * step - 1 + (reserved if faces == 6 else 0) <= width
        ),
        1,
    )
    lines: list[Text] = []
    for face in range(0, 6, count):
        if face:
            lines.append(Text())
        lines.extend(
            row[face * step:(face + count) * step - 1] for row in rows
        )

    return lines
