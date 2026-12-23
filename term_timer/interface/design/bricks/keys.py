"""Keys: what can be pressed, or turned on the cube."""
from collections.abc import Iterable
from typing import NamedTuple

from rich.text import Text

from term_timer.interface.design.bricks.text import STANDARD_WIDTH
from term_timer.interface.design.bricks.text import flow
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme


class Key(NamedTuple):
    """A key, what it does, and the faces turned back and forth for it."""

    key: str
    label: str
    faces: str = ''


def keys(
        theme: TerminalTheme,
        offered: Iterable[Key],
        width: int,
        *,
        gestures: bool | None = None,
) -> list[Text]:
    """
    Offer keys, one after the other.

    Args:
        theme: The theme to take the colours from.
        offered: The keys.
        width: Columns available.
        gestures: Whether to show the gestures of the cube, by default when
            the width is the one of a screen that is not narrow. False
            when no cube is connected.

    Returns:
        The lines, none wider than asked.

    """
    if gestures is None:
        gestures = width >= STANDARD_WIDTH

    items = []
    for key, label, faces in offered:
        item = paint(theme, (hold(key), 'bold key'))
        if faces and gestures:
            item.append_text(paint(
                theme, hold(' '), (f'↺{ faces.replace(" ", "") }', 'step'),
            ))
        item.append_text(paint(theme, (hold(f' { label }'), 'dim')))
        items.append(item)

    return flow(items, width)
