"""Beside: blocks next to each other when there is room for it."""
from collections.abc import Sequence
from itertools import zip_longest

from rich.text import Text

from term_timer.interface.design.bricks.text import align


def beside(
        blocks: Sequence[Sequence[Text]],
        width: int,
        gap: int = 6,
) -> list[Text]:
    """
    Lay blocks out side by side, or one under the other.

    Args:
        blocks: The lines of each block, one without lines being left out.
        width: Columns available, none of the blocks being wider.
        gap: Columns between two blocks. Without room for them all, a blank
            line parts them instead.

    Returns:
        The lines, none wider than asked.

    """
    drawn = [block for block in blocks if block]
    if not drawn:
        return []

    sizes = [max(line.cell_len for line in block) for block in drawn]
    if sum(sizes) + gap * (len(sizes) - 1) > width:
        first, *others = drawn
        return [
            *first,
            *(line for block in others for line in (Text(), *block)),
        ]

    lines = []
    for row in zip_longest(*drawn, fillvalue=Text()):
        # Nothing is added after the last text, nor taken from it: its
        # blanks may be painted, as the facelets of a cube are
        last = max(
            (index for index, cell in enumerate(row) if cell), default=0,
        )
        lines.append(Text(' ' * gap).join(
            [*map(align, row[:last], sizes), row[last]],
        ))

    return lines
