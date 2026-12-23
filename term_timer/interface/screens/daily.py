"""Screen of the dailies: the attendance, and the last days played."""
from typing import Final

from rich.text import Text

from term_timer.constants import DAILY_DAYS_LISTED
from term_timer.constants import WEEK_DAYS
from term_timer.formatter import cube_name
from term_timer.formatter import format_term_timer_daily_url
from term_timer.formatter import format_time
from term_timer.formatter import plural
from term_timer.interface.design.bricks.beside import beside
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.frame import section
from term_timer.interface.design.bricks.grid import grid
from term_timer.interface.design.bricks.sheet import sheet
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import STANDARD_WIDTH
from term_timer.interface.design.bricks.text import linked
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_sheet
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.stats import DailySummary

# Width from which the last days have their frame on the right, and its own
LARGE_WIDTH: Final = 120
DAYS_WIDTH: Final = 55

COLUMNS: Final = (
    Column('Date'), Column('Day'), Column('Total', right=True),
    Column('Mean', right=True), Column('Best', right=True),
)

# A label, then the parts of its value and their styles
Fact = tuple[str, tuple[tuple[str, str], ...]]


def facts(summary: DailySummary) -> list[Fact]:
    """
    Tell the attendance, then the best day and the worst one.

    Args:
        summary: The days, one at least being played.

    Returns:
        Each label and the parts of its value.

    """
    streak, record = summary.current_streak, summary.longest_streak
    ago = summary.days_since_last

    pairs: list[Fact] = [
        ('Days', ((str(len(summary.played_days)), 'bold text'),)),
        ('Solves', (
            (str(summary.total_solves), 'text'),
            (f' { summary.solves_per_day:.2f} per day', 'dim'),
        )),
        ('Since', ((str(summary.played_days[0]), 'text'),)),
        ('Span', (
            (plural(summary.span, 'day'), 'text'),
            (f' { summary.participation * 100:.2f}% played', 'dim'),
        )),
        ('Streak', ((plural(len(streak), 'day'), 'bold text'),)),
        ('Record', (
            (plural(len(record), 'day'), 'text'),
            (f' { record[0] } → { record[-1] }', 'dim'),
        )),
        ('Last', (
            (str(summary.played_days[-1]), 'text'),
            (f' { plural(ago, "day") } ago' if ago else ' today', 'dim'),
        )),
    ]
    pairs.extend(
        (label, (
            (format_time(found[1]).strip(), colour), (f' { found[0] }', 'dim'),
        ))
        for label, colour, found in (
            ('Best', 'best', summary.best_day),
            ('Worst', 'bad', summary.worst_day),
        ) if found
    )

    return pairs


def draw_dailies(
        summary: DailySummary, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the attendance and the last days, side by side on a large screen.

    Args:
        summary: The days, one at least being played.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    large = width >= LARGE_WIDTH
    right = DAYS_WIDTH if large else width
    left = width - right - 1 if large else width
    sides = width >= STANDARD_WIDTH
    room = inner(left, sides=sides)

    attendance = [
        *sheet(
            theme,
            [(label, paint(theme, *parts)) for label, parts in facts(summary)],
            room, 2,
        ),
        Text(),
        *section(theme, 'Attendance', room),
        *grid(
            theme,
            {day: stats.total for day, stats in summary.days.items()},
            summary.today, room,
        ),
    ]
    days = table(
        theme, COLUMNS,
        [
            [
                linked(
                    theme, str(day),
                    format_term_timer_daily_url(summary.cube_size, str(day)),
                ),
                paint(theme, (WEEK_DAYS[day.weekday()], 'dim')),
                paint(theme, (str(stats.total), 'bold text')),
                paint(theme, (format_time(stats.mean).strip(), 'text')),
                paint(theme, (format_time(stats.best).strip(), 'best')),
            ]
            for day, stats in list(summary.days.items())[-DAILY_DAYS_LISTED:]
        ],
        inner(right, sides=sides),
    )
    if large:
        height = max(len(attendance), len(days))
        attendance += [Text()] * (height - len(attendance))
        days += [Text()] * (height - len(days))

    frames = [
        frame(
            theme,
            paint(
                theme, ('Dailies', 'bold text'),
                (f' { cube_name(summary.cube_size) }', 'dim'),
            ),
            attendance, left,
            state=paint(
                theme, ('✓ daily done', 'bold good') if summary.daily_done
                else ('◌ daily pending', 'bold caution'),
            ),
            colour='accent', sides=sides,
        ),
        frame(
            theme, paint(theme, ('Last days', 'bold text')), days, right,
            dot='dim', sides=sides,
        ),
    ]
    if large:
        return beside(frames, width, gap=1)

    return [line for lines in frames for line in lines]


def plain_dailies(summary: DailySummary) -> list[str]:
    """
    Write the attendance for a file, and every day played.

    Args:
        summary: The days, one at least being played.

    Returns:
        A line a figure, then a line a day.

    """
    return [
        plain_heading('daily', cube_name(summary.cube_size)),
        *plain_sheet([
            *(
                (label, ''.join(text for text, _ in parts))
                for label, parts in facts(summary)
            ),
            ('Today', 'done' if summary.daily_done else 'pending'),
        ]),
        '',
        *plain_table(COLUMNS, [
            [
                str(day), WEEK_DAYS[day.weekday()], str(stats.total),
                format_time(stats.mean), format_time(stats.best),
            ]
            for day, stats in summary.days.items()
        ]),
    ]
