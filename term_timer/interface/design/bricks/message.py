"""Message: a light and a sentence."""
from typing import Final
from typing import Literal

from rich.text import Text

from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.theme import TerminalTheme

MessageKind = Literal['good', 'caution', 'bad', 'none', 'wait']

# The sign tells the kind without the colour
LIGHTS: Final[dict[MessageKind, tuple[str, str]]] = {
    'good': ('● ', 'bold good'),
    'caution': ('▲ ', 'bold caution'),
    'bad': ('✕ ', 'bold bad'),
    'none': ('○ ', 'bold dim'),
    'wait': ('◌ ', 'bold accent'),
}


def message(
        theme: TerminalTheme,
        kind: MessageKind,
        content: Content,
        width: int,
) -> list[Text]:
    """
    Say something.

    Args:
        theme: The theme to take the colours from.
        kind: What the light tells.
        content: The sentence.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    light = paint(theme, LIGHTS[kind])

    return wrap(Text.assemble(light, content), width, light.cell_len)
