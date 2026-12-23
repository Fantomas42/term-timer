"""Screen of an empty history: a sentence, and the command to run."""
from rich.text import Text

from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme


def draw_empty(
        sentence: str, command: str, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Say that there is nothing to show.

    Args:
        sentence: What is missing.
        command: The command helping with it.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    return message(
        theme, 'none',
        paint(theme, (sentence, 'text'), ' ', (hold(command), 'link')),
        width,
    )


def plain_empty(sentence: str, command: str) -> list[str]:
    """
    Say the same thing for a file.

    Args:
        sentence: What is missing.
        command: The command helping with it.

    Returns:
        A single line.

    """
    return [f'{ sentence } { command }']
