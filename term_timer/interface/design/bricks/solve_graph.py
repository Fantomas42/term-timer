"""Graph of a solve: a value from its start to its end, over its steps."""
from collections.abc import Sequence
from typing import NamedTuple

from rich.text import Text

from term_timer.interface.design.bricks.curve import AXIS
from term_timer.interface.design.bricks.curve import Series
from term_timer.interface.design.bricks.curve import curve
from term_timer.interface.design.bricks.curve import curve_legend
from term_timer.interface.design.bricks.curve import mean_note
from term_timer.interface.design.bricks.frame import section
from term_timer.interface.design.bricks.text import flow
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme


class Stretch(NamedTuple):
    """A step under the graph, and how much of it the step takes."""

    name: str
    colour: str
    size: float


def step_axis(
        theme: TerminalTheme,
        steps: Sequence[Stretch],
        margin: int,
        room: int,
) -> list[Text]:
    """
    Draw the axis of a solve, a mark and a name at the start of its steps.

    Args:
        theme: The theme to take the colours from.
        steps: The steps, in their order.
        margin: Columns on the left of the axis.
        room: Columns of the axis.

    Returns:
        The axis, and the names: in their places when they all fit there,
        one after the other when they do not.

    """
    total = sum(step.size for step in steps) or 1
    axis = Text()
    names = Text()
    placed = True
    elapsed = 0.
    for index, (name, colour, size) in enumerate(steps):
        elapsed += size
        slot = round(elapsed / total * room) - axis.cell_len
        mark = '┬' if index and slot else ''
        axis.append_text(paint(
            theme, (mark, 'line'), ('─' * (slot - len(mark)), colour),
        ))
        label = paint(theme, (name, colour))
        # The last name needs no space after it
        needed = label.cell_len + (index < len(steps) - 1)
        placed = placed and needed <= slot
        names.append_text(label)
        names.append(' ' * (slot - label.cell_len))

    lines = [paint(
        theme, ' ' * margin, (' └', 'line'), axis,
        ('─' * (room - axis.cell_len), 'line'),
    )]
    indent = ' ' * (margin + AXIS)
    if placed:
        lines.append(Text.assemble(indent, names))
    else:
        lines.extend(
            Text.assemble(indent, line)
            for line in flow(
                [paint(theme, (hold(step.name), step.colour))
                 for step in steps],
                room, gap=2,
            )
        )

    return lines


def solve_graph(  # ruff: ignore[too-many-parameters]
        theme: TerminalTheme,
        title: str,
        series: Sequence[Series],
        width: int,
        *,
        unit: str = '',
        steps: Sequence[Stretch] = (),
        rows: int = 6,
        digits: int = 1,
        whole: float | None = None,
        invert: bool = False,
) -> list[Text]:
    """
    Draw values along a solve, and a legend for several series.

    Args:
        theme: The theme to take the colours from.
        title: What is drawn.
        series: The values, evenly spread, all series being as long. The
            last one is on top of the others.
        width: Columns available.
        unit: Unit of the values.
        steps: The steps under the graph, no axis being drawn without them.
        rows: Lines of the curve.
        digits: Decimals of the scale.
        whole: The value of the whole solve, a rule drawn behind the curves.
        invert: Whether the lowest value is at the top.

    Returns:
        The lines, none wider than asked, nothing without a value.

    """
    drawn = curve(
        theme, series, width, rows=rows, digits=digits,
        mean=whole, invert=invert,
    )
    if drawn is None:
        return []

    lines = [
        *section(theme, title, width, paint(theme, (unit, 'dim'))),
        *(curve_legend(theme, series, width) if len(series) > 1 else ()),
        *drawn.lines,
    ]
    if steps:
        lines.extend(step_axis(theme, steps, drawn.margin, drawn.room))
    if whole is not None:
        blank = '' if unit == '%' else ' '
        lines.append(mean_note(
            theme, drawn, f'{ whole:.{digits}f}{ blank }{ unit }'.rstrip(),
            'whole solve',
        ))

    return lines
