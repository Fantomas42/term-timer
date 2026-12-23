"""Gap: how far ahead or behind a ghost, a sign telling it as well."""
from rich.text import Text

from term_timer.formatter import format_duration
from term_timer.interface.design.bricks.bar import FULL
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme


def gap(theme: TerminalTheme, delta: int) -> Text:
    """
    Tell a gap, in a cell of a table.

    Args:
        theme: The theme to take the colours from.
        delta: Nanoseconds, under zero when ahead. A tie counts as ahead.

    Returns:
        The gap in seconds, signed.

    """
    if delta > 0:
        return paint(theme, (f'▼ +{ format_duration(delta) }', 'bad'))

    return paint(theme, (f'▲ { format_duration(delta) }', 'good'))


def gap_bar(
        theme: TerminalTheme,
        delta: int,
        largest: int,
        width: int,
) -> Text:
    """
    Draw a gap from an axis: ahead on the left, behind on the right.

    Args:
        theme: The theme to take the colours from.
        delta: Nanoseconds, under zero when ahead.
        largest: Nanoseconds of the widest gap drawn next to this one.
        width: Columns available, one of an even number being left blank.

    Returns:
        A text exactly as wide as asked. A gap that is not nothing is seen.

    """
    half = (width - 1) // 2
    size = 0
    if delta:
        size = round(abs(delta) / max(abs(largest), abs(delta)) * half)
        size = max(1, size)
    ahead, behind = (size, 0) if delta < 0 else (0, size)

    return paint(
        theme,
        ' ' * (half - ahead), (FULL * ahead, 'good'),
        ('│', 'line'),
        (FULL * behind, 'bad'), ' ' * (width - half - 1 - behind),
    )
