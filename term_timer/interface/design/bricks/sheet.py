"""Sheet: labels and their values, in as many columns as possible."""
from collections.abc import Sequence

from rich.text import Text

from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.theme import TerminalTheme

LABEL_GAP = 2
COLUMN_GAP = 3


def sheet(
        theme: TerminalTheme,
        pairs: Sequence[tuple[str, Content]],
        width: int,
        columns: int | None = None,
) -> list[Text]:
    """
    Lay labels and values out, reading down each column.

    Args:
        theme: The theme to take the colours from.
        pairs: Each label and its value.
        width: Columns available.
        columns: How many pairs a line holds at most.

    Returns:
        The lines, none wider than asked.

    """
    if not pairs:
        return []

    items = [
        (paint(theme, (label, 'dim')), wrap(value, width))
        for label, value in pairs
    ]
    label_width = max(label.cell_len for label, _ in items) + LABEL_GAP
    value_width = max(
        line.cell_len for _, lines in items for line in lines
    )
    count = (width + COLUMN_GAP) // (label_width + value_width + COLUMN_GAP)
    if columns is not None:
        count = min(count, columns)

    folded = any(
        len(lines) > 1 or len(wrap(label, width)) > 1
        for label, lines in items
    )
    if count <= 1 or folded:
        # A label wider than half of the screen leaves room to its value
        hang = min(label_width, width // 2)
        return [
            line
            for (label, _), (_, value) in zip(items, pairs, strict=True)
            for line in wrap(
                    Text.assemble(align(label, label_width), value),
                    width, hang,
            )
        ]

    cells = [
        Text.assemble(
            align(label, label_width), align(lines[0], value_width),
        )
        for label, lines in items
    ]
    height = -(-len(cells) // count)
    lines = [
        Text(' ' * COLUMN_GAP).join(
            cells[index::height],
        )
        for index in range(height)
    ]
    for line in lines:
        line.rstrip()

    return lines
