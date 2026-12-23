"""Graph of a trend: solves in their order, their averages over them."""
from collections.abc import Sequence
from typing import Final

from rich.text import Text

from term_timer.interface.design.bricks.curve import AXIS
from term_timer.interface.design.bricks.curve import DOTS_WIDE
from term_timer.interface.design.bricks.curve import Series
from term_timer.interface.design.bricks.curve import column_of
from term_timer.interface.design.bricks.curve import curve
from term_timer.interface.design.bricks.curve import mean_note
from term_timer.interface.design.bricks.text import flow
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme

# Values under which every one of them is numbered, when there is room
FEW: Final = 12
MOST_MARKS: Final = 10

# Columns between two numbers of the axis, on a long trend
MARK_GAP: Final = 9


def ranks(count: int, room: int) -> dict[int, int]:
    """
    Choose the values numbered under the axis.

    Args:
        count: Number of values.
        room: Columns of the axis.

    Returns:
        The rank of a value, from one, by its column.

    """
    wide = max(MARK_GAP if count > FEW else 0, len(str(count)) + 1)
    parts = max(1, min(count - 1, MOST_MARKS, room // wide))
    chosen = sorted({
        round((count - 1) * part / parts) for part in range(parts + 1)
    })

    return {
        column_of(index, count, room * DOTS_WIDE) // DOTS_WIDE: index + 1
        for index in chosen
    }


def trend_graph(  # ruff: ignore[too-many-parameters]
        theme: TerminalTheme,
        series: Sequence[Series],
        width: int,
        *,
        rows: int = 18,
        digits: int = 1,
        mean: float | None = None,
        unit: str = '',
        legend: str = '',
) -> list[Text]:
    """
    Draw values against their rank, and a legend for several series.

    A series alone has a legend when it has a note.

    Args:
        theme: The theme to take the colours from.
        series: The values, all series being as long. The last one is on
            top of the others.
        width: Columns available.
        rows: Lines of the curves.
        digits: Decimals of the scale.
        mean: Level of a rule drawn behind the curves.
        unit: Unit of the mean.
        legend: What the notes of the series are.

    Returns:
        The lines, none wider than asked, nothing without a value.

    """
    drawn = curve(theme, series, width, rows=rows, digits=digits, mean=mean)
    if drawn is None:
        return []

    lines = []
    if len(series) > 1 or series[0].note:
        items = [
            paint(
                theme, (hold(f'● { one.name }'), one.colour),
                (hold(f' { one.note }') if one.note else '', 'text'),
            )
            for one in series
        ]
        if legend:
            items.append(paint(theme, (hold(legend), 'dim')))
        lines.extend(flow(items, width))
        lines.append(Text())
    lines.extend(drawn.lines)

    marks = ranks(len(series[0].values), drawn.room)
    axis = ''.join(
        '┬' if column in marks else '─' for column in range(drawn.room)
    )
    numbers = ''
    for column, rank in marks.items():
        text = str(rank)
        start = min(column - len(text) // 2, drawn.room - len(text))
        numbers = numbers.ljust(max(0, start)) + text
    lines.extend((
        paint(theme, ' ' * drawn.margin, (f' └{ axis }', 'line')),
        paint(theme, ' ' * (drawn.margin + AXIS), (numbers, 'dim')),
    ))

    if mean is not None:
        lines.append(mean_note(
            theme, drawn, f'{ mean:.{digits}f} { unit }'.rstrip(),
        ))

    return lines
