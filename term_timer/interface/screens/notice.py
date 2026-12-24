"""A sentence alone: nothing found, or what went wrong."""
from collections.abc import Callable

from rich.text import Text

from term_timer.interface.design.bricks.message import MessageKind
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import markup
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain
from term_timer.interface.design.theme import TerminalTheme


def notice(
        kind: MessageKind, sentence: str, command: str = '',
) -> tuple[
    Callable[[TerminalTheme, int], list[Text]], Callable[[], list[str]],
]:
    """
    Prepare a sentence, the light being left out of a file.

    Args:
        kind: What the light tells.
        sentence: The sentence, written as it is.
        command: The command helping with it.

    Returns:
        What the door presents: the drawing, and the plain text.

    """
    def draw(theme: TerminalTheme, width: int) -> list[Text]:
        content = paint(theme, (sentence, 'text'))
        if command:
            content = paint(theme, content, ' ', (hold(command), 'link'))

        return message(theme, kind, content, width)

    return draw, lambda: [plain(f'{ sentence } { command }')]


def remark(kind: MessageKind, source: str) -> tuple[
    Callable[[TerminalTheme, int], list[Text]], Callable[[], list[str]],
]:
    """
    Prepare a sentence some words of which have a colour of their own.

    Args:
        kind: What the light tells.
        source: The sentence, with the tags of the theme: any part coming
            from the user has to be escaped.

    Returns:
        What the door presents: the drawing, and the plain text.

    """
    return (
        lambda theme, width: message(
            theme, kind, markup(theme, source), width,
        ),
        lambda: [plain(Text.from_markup(source, emoji=False))],
    )


def parting() -> tuple[
    Callable[[TerminalTheme, int], list[Text]], Callable[[], list[str]],
]:
    """
    Part two screens in a file, their frames being enough elsewhere.

    Returns:
        What the door presents: nothing to draw, and a blank line.

    """
    return lambda _theme, _width: [], lambda: ['']
