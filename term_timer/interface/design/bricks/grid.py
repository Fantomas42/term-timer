"""Grid: the attendance, a column a week."""
from collections.abc import Mapping
from datetime import date
from datetime import timedelta
from typing import Final

from rich.text import Text

from term_timer.constants import MONTH_INITIALS
from term_timer.constants import PUNCHCARD_LEVELS
from term_timer.constants import PUNCHCARD_STYLES
from term_timer.constants import WEEK_DAYS
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import flow
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme

# Columns of the names of the days, their space included
GUTTER: Final = 4

PLAYED: Final = '█'
MISSED: Final = '·'


def grid(
        theme: TerminalTheme,
        days: Mapping[date, int],
        today: date,
        width: int,
) -> list[Text]:
    """
    Draw the days played, from the first one to today.

    A week takes two columns, a single one when they would not all fit. When
    even that is too much, the oldest weeks are left out.

    Args:
        theme: The theme to take the colours from.
        days: Attempts of each day played.
        today: The day in progress: not missed as long as it lasts.
        width: Columns available.

    Returns:
        The lines, none wider than asked, nothing when no day was played.

    """
    if not days:
        return []

    first = min(days)
    monday = first - timedelta(days=first.weekday())
    count = (today - monday).days // 7 + 1
    size = 2 if GUTTER + count * 2 <= width else 1
    shown = min(count, (width - GUTTER) // size)
    weeks = [
        monday + timedelta(weeks=index) for index in range(count - shown, count)
    ]

    def cell(day: date) -> tuple[str, str]:
        if not first <= day <= today:
            return ' ' * size, 'dim'
        level = sum(days.get(day, 0) >= floor for floor in PUNCHCARD_LEVELS)
        if level:
            return PLAYED * size, PUNCHCARD_STYLES[level - 1]
        return MISSED * size, 'caution' if day == today else 'dim'

    months = ''
    month = 0
    for week in weeks:
        initial = MONTH_INITIALS[week.month - 1]
        months += (' ' if week.month == month else initial).ljust(size)
        month = week.month

    legend = [paint(theme, ('attempts', 'dim'))]
    for floor, style in zip(PUNCHCARD_LEVELS, PUNCHCARD_STYLES, strict=True):
        more = '+' if floor == PUNCHCARD_LEVELS[-1] else ''
        legend.append(paint(
            theme, (PLAYED, style), (hold(f' { floor }{ more }'), 'dim'),
        ))
    legend.append(paint(theme, (hold(f'{ MISSED } missed'), 'dim')))

    return [
        paint(theme, ' ' * GUTTER, (months, 'dim')),
        *(
            paint(
                theme, align(paint(theme, (name, 'dim')), GUTTER),
                *(cell(week + timedelta(days=index)) for week in weeks),
            )
            for index, name in enumerate(WEEK_DAYS)
        ),
        *(
            Text.assemble(' ' * GUTTER, line)
            for line in flow(legend, width - GUTTER, gap=2)
        ),
    ]
