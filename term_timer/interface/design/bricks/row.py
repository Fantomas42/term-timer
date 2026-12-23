"""Labelled line of a session, its label in the gutter."""
from typing import Final

from rich.text import Text

from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.theme import TerminalTheme

# Columns of the gutter, its space included
GUTTER: Final = 12


def row(
        theme: TerminalTheme,
        label: str,
        content: Content,
        width: int,
        colour: str = 'dim',
) -> list[Text]:
    """
    Write a value next to its label, folded under itself.

    Args:
        theme: The theme to take the colours from.
        label: The label, empty to go on with the line above.
        content: The value.
        width: Columns available.
        colour: Name of the style of the label.

    Returns:
        The lines, none wider than asked.

    """
    head = paint(theme, (label, colour))
    lines = wrap(content, width - GUTTER)
    # A label too long for the gutter is written above its value
    above = wrap(head, width)
    first = Text()
    if len(above) == 1 and head.cell_len < GUTTER:
        first = above.pop()

    return [
        *above,
        *(
            Text.assemble(align(Text() if index else first, GUTTER), line)
            for index, line in enumerate(lines)
        ),
    ]
