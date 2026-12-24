"""Frame and section: what gathers lines under a title."""
from collections.abc import Sequence

from rich.text import Text

from term_timer.interface.design.bricks.text import COMPACT_WIDTH
from term_timer.interface.design.bricks.text import STANDARD_WIDTH
from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import flow
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.theme import TerminalTheme

# Columns the two sides take, their spaces included
SIDES = 4

# Columns a rule needs besides a text: its ends, its spaces, one dash
RULE = 7


def compact(width: int) -> int:
    """
    Bound a screen which has no use of a large terminal.

    Those of a session share this bound, their frames being aligned.

    Args:
        width: Columns of the terminal.

    Returns:
        The columns to draw it in.

    """
    return min(width, COMPACT_WIDTH)


def inner(width: int, *, sides: bool | None = None) -> int:
    """
    Measure what a frame leaves to its body.

    Args:
        width: Columns of the frame.
        sides: Whether it has sides, as given to ``frame``.

    Returns:
        The columns of the body.

    """
    if sides is None:
        sides = width >= STANDARD_WIDTH

    return width - SIDES if sides else width


def frame(  # ruff: ignore[too-many-parameters]
        theme: TerminalTheme,
        title: Content,
        body: Sequence[Content],
        width: int,
        *,
        state: Content = '',
        foot: Content = '',
        colour: str = 'line',
        dot: str | None = '',
        sides: bool | None = None,
) -> list[Text]:
    """
    Draw a frame, a mere rule on a narrow screen.

    A text too long for the rule it is written in goes to the body.

    Args:
        theme: The theme to take the colours from.
        title: Text on the left of the top rule.
        body: Lines of the body, folded when they are too wide.
        width: Columns of the frame.
        state: Text on the right of the top rule.
        foot: Text on the right of the bottom rule.
        colour: Name of the colour of the frame, telling its state.
        dot: Name of the colour of the light before the title, the one of
            the frame when empty, None for no light.
        sides: Whether to draw the sides, by default when the width is the
            one of a screen that is not narrow. To be given to frames
            sharing a screen.

    Returns:
        The lines, none wider than asked.

    """
    if sides is None:
        sides = width >= STANDARD_WIDTH
    room = inner(width, sides=sides)

    def rule(ends: str, left: Text, right: Text) -> Text:
        texts = [
            Text.assemble(' ', text, ' ') if text else text
            for text in (left, right)
        ]
        dashes = width - SIDES - sum(text.cell_len for text in texts)
        return paint(
            theme,
            (f'{ ends[0] }─', colour), texts[0],
            ('─' * dashes, colour), texts[1],
            (f'─{ ends[1] }', colour),
        )

    light = () if dot is None else (('● ', dot or colour),)
    top, *head = wrap(paint(theme, *light, title), width - RULE)

    right = wrap(state, room)
    used = top.cell_len + right[0].cell_len + RULE + 2
    if right[0] and (len(right) > 1 or used > width):
        head.extend(right)
        right = [Text()]

    bottom = wrap(foot, room)
    tail: list[Text] = []
    if len(bottom) > 1 or bottom[0].cell_len > width - RULE:
        tail = bottom
        bottom = [Text()]

    lines = [
        *head,
        *(line for content in body for line in wrap(content, room)),
        *tail,
    ]
    if sides:
        lines = [
            paint(theme, ('│ ', colour), align(line, room), (' │', colour))
            for line in lines
        ]
    ends = '╭╮╰╯' if sides else '────'

    lines.insert(0, rule(ends[:2], top, right[0]))
    if sides or bottom[0]:
        lines.append(rule(ends[2:], Text(), bottom[0]))

    return lines


def living_frame(  # ruff: ignore[too-many-parameters]
        theme: TerminalTheme,
        title: Content,
        body: Sequence[Content],
        width: int,
        *,
        state: Content = '',
        colour: str = 'accent',
        sides: bool | None = None,
) -> list[Text]:
    """
    Draw a frame still written over in place, open on its right.

    A line as wide as the screen takes two rows as soon as the window gets
    narrower, before anything can be drawn again: a whole frame would leave
    pieces of itself in the history. It closes once it is settled, with
    ``frame``, its body being folded at the same places.

    Args:
        theme: The theme to take the colours from.
        title: Text of the top rule.
        body: Lines of the body, folded when they are too wide.
        width: Columns of the frame, once it is closed.
        state: Text after the title.
        colour: Name of the colour of the frame, telling its state.
        sides: Whether it will have sides, as given to ``frame``.

    Returns:
        The lines, none wider than asked.

    """
    if sides is None:
        sides = width >= STANDARD_WIDTH
    room = inner(width, sides=sides)
    left, corner = ('│ ', '╭─ ') if sides else ('', '── ')

    first, *head = flow(
        [paint(theme, ('● ', colour), title), *([state] if state else [])],
        width - RULE,
    )
    lines = [
        *head, *(line for content in body for line in wrap(content, room)),
    ]

    return [
        paint(theme, (corner, colour), first),
        *(paint(theme, (left, colour), line) for line in lines),
    ]


def section(
        theme: TerminalTheme,
        title: str,
        width: int,
        note: Content = '',
) -> list[Text]:
    """
    Open a part of a frame.

    Args:
        theme: The theme to take the colours from.
        title: Name of the part.
        width: Columns available.
        note: Text at the end of the rule, under it when it is too long.

    Returns:
        The lines, none wider than asked.

    """
    *head, last = wrap(paint(theme, (title, 'dim')), width - 2)
    notes = wrap(note, width)
    end = notes.pop() if len(notes) == 1 and notes[0] else Text()
    if last.cell_len + end.cell_len + 3 > width:
        notes, end = [end], Text()
    if end:
        end = Text.assemble(' ', end)
    dashes = width - last.cell_len - 1 - end.cell_len

    return [
        *head,
        paint(theme, last, ' ', ('─' * dashes, 'faint'), end),
        *(line for line in notes if line),
    ]
