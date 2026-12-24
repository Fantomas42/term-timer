"""A race: the time to beat, the gaps with the ghost, who wins."""
from collections.abc import Sequence
from typing import Final

from rich.text import Text

from term_timer.formatter import format_duration
from term_timer.formatter import format_time
from term_timer.interface.design.bricks.gap import gap_bar
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme

# Columns of the bar of a gap: under the first, it tells nothing
SHORTEST_GAPS: Final = 11
LONGEST_GAPS: Final = 29


def outrun(time: int, target: int) -> tuple[str, str]:
    """
    Tell who wins.

    Args:
        time: Time of the attempt, its penalty included, 0 for a DNF.
        target: The time to beat. A tie is a win.

    Returns:
        A word and the name of its colour.

    """
    return ('WIN', 'good') if 0 < time <= target else ('LOSS', 'bad')


def margin(time: int, target: int) -> str:
    """
    Tell by how much a race is won or lost, its sign being told already.

    Args:
        time: Time of the attempt.
        target: The time to beat.

    Returns:
        A few words.

    """
    if time == target:
        return 'tie'

    return f'by { format_duration(abs(time - target)) }'


def spell_target(target: int | None) -> str:
    """
    Tell the time to beat in a file.

    Args:
        target: The time, None when nothing is raced yet.

    Returns:
        A few words, none without a time.

    """
    return '' if target is None else f'to beat { format_time(target) }'


def draw_target(
        theme: TerminalTheme, target: int | None, state: str, colour: str,
) -> Text:
    """
    Tell the time to beat, on the right of a title.

    Args:
        theme: The theme to take the colours from.
        target: The time, None when nothing is raced yet.
        state: What is told then.
        colour: Name of the colour of that state.

    Returns:
        The text.

    """
    if target is None:
        return paint(theme, (state, colour))

    return paint(
        theme, (hold('to beat '), 'dim'), (format_time(target), 'bold text'),
    )


def draw_lead(theme: TerminalTheme, delta: int) -> Text:
    """
    Tell where the ghost is, as of the last step.

    Args:
        theme: The theme to take the colours from.
        delta: Nanoseconds, under zero when ahead.

    Returns:
        The text, which is never folded.

    """
    word, colour = ('behind', 'bad') if delta > 0 else ('ahead', 'good')

    return paint(
        theme, (hold(f'{ word } by '), 'dim'),
        (format_duration(abs(delta)), f'bold { colour }'),
    )


def draw_gaps(
        theme: TerminalTheme, gaps: Sequence[int | None], room: int,
) -> list[Text]:
    """
    Draw the gaps of the steps round an axis, on the same scale.

    Args:
        theme: The theme to take the colours from.
        gaps: Nanoseconds, under zero when ahead, None without a ghost.
        room: Columns available.

    Returns:
        A text a step, none at all when the room is too short.

    """
    size = min(LONGEST_GAPS, room)
    if size < SHORTEST_GAPS:
        return []

    largest = max(abs(gap) for gap in gaps if gap is not None)

    return [
        Text() if gap is None else gap_bar(theme, gap, largest, size)
        for gap in gaps
    ]
