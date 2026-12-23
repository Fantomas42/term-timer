"""Bar: a share, a progress, the steps of a solve."""
from collections.abc import Sequence
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.formatter import format_duration
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import flow
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme

FULL: Final = '━'
EMPTY: Final = '─'
RECOGNITION: Final = '╌'

# Under this width, a progress is better told by its numbers alone
SHORTEST: Final = 4


class Split(NamedTuple):
    """A step of a solve, its times in nanoseconds."""

    name: str
    colour: str
    recognition: int
    execution: int
    # What the legend calls it, for the pairs told together as F2L
    group: str = ''


def bar(
        theme: TerminalTheme,
        ratio: float,
        width: int,
        colour: str = 'accent',
        *,
        back: bool = True,
) -> Text:
    """
    Draw a share, to be written next to its number.

    Args:
        theme: The theme to take the colours from.
        ratio: The share, from 0 to 1.
        width: Columns of the whole.
        colour: Name of the colour of the share.
        back: Whether the rest is drawn, or left blank.

    Returns:
        A text exactly as wide as asked. A share that is not nothing is seen.

    """
    size = round(max(0., min(1., ratio)) * width)
    if ratio > 0:
        size = max(1, size)

    return paint(
        theme,
        (FULL * size, colour),
        ((EMPTY if back else ' ') * (width - size), 'faint'),
    )


def progress(  # ruff: ignore[too-many-parameters, too-many-positional-parameters]
        theme: TerminalTheme,
        done: int,
        total: int,
        width: int,
        colour: str = 'accent',
        longest: int = 30,
) -> list[Text]:
    """
    Draw what is done out of a total, and tell it.

    Args:
        theme: The theme to take the colours from.
        done: What is done.
        total: The total, 0 when there is nothing to do.
        width: Columns available.
        colour: Name of the colour of the bar.
        longest: Columns the bar takes at most.

    Returns:
        A single line.

    """
    count = paint(theme, (f'{ done }/{ total }', 'dim'))
    room = min(longest, width - count.cell_len - 1)
    if room < SHORTEST:
        return [count]

    ratio = done / total if total else 0

    return [Text.assemble(bar(theme, ratio, room, colour), ' ', count)]


def step_bar(
        theme: TerminalTheme,
        splits: Sequence[Split],
        width: int,
) -> list[Text]:
    """
    Draw the steps of a solve to scale, and their legend.

    Args:
        theme: The theme to take the colours from.
        splits: The steps, in their order.
        width: Columns available.

    Returns:
        The lines, none wider than asked, nothing for a solve without time.

    """
    total = sum(split.recognition + split.execution for split in splits)
    if not total:
        return []

    line = Text()
    elapsed = 0
    groups: dict[str, tuple[str, int]] = {}
    for name, colour, recognition, execution, group in splits:
        spent = recognition + execution
        elapsed += spent
        size = round(elapsed / total * width) - line.cell_len
        looked = round(size * recognition / spent) if spent else 0
        line.append_text(paint(
            theme,
            (RECOGNITION * looked, colour), (FULL * (size - looked), colour),
        ))
        first, before = groups.get(group or name, (colour, 0))
        groups[group or name] = first, before + spent

    legend = [
        paint(
            theme, (hold(name), colour), hold(f' { format_duration(spent) }'),
            (hold(f' { spent / total * 100:.0f}%'), 'dim'),
        )
        for name, (colour, spent) in groups.items()
    ]
    legend.append(paint(
        theme,
        (hold(f'{ RECOGNITION } recognition { FULL } execution'), 'dim'),
    ))

    return [align(line, width), *flow(legend, width)]
