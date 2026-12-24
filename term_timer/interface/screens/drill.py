"""A drill: what is drilled, its reps one after the other, its summary."""
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.constants import SECOND
from term_timer.formatter import fluency_tone
from term_timer.formatter import format_time
from term_timer.interface.design.bricks.bar import bar
from term_timer.interface.design.bricks.beside import beside
from term_timer.interface.design.bricks.curve import Series
from term_timer.interface.design.bricks.frame import compact
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.frame import section
from term_timer.interface.design.bricks.sheet import sheet
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import STANDARD_WIDTH
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.bricks.trend_graph import trend_graph
from term_timer.interface.design.plain import NOTHING as NOTHING_PLAIN
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_sheet
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.cases import NOTHING
from term_timer.stats import DrillStatistics

GAP: Final = '  '

# Columns of the reps: they come one at a time, the widths are chosen
# before the values are known
REP_COLUMNS: Final = (
    ('Rep', 5), ('Time', 9), ('Delta', 7), ('TPS', 5), ('Fluency', 7),
)

# Columns of the bar of a rep: under the first, it tells nothing
SHORTEST_BAR: Final = 6
LONGEST_BAR: Final = 30

# Part of the bar the first rep takes, the next ones being drawn to its
# scale: some are slower
FIRST_SHARE: Final = 2 / 3

SUMMARY_COLUMNS: Final = (
    Column('Rep'), Column('Time', right=True), Column('TPS', right=True),
    Column('Fluency', right=True),
)

# Two graphs next to each other, from this width on
TWO_GRAPHS: Final = 90
GRAPH_GAP: Final = 3
GRAPH_ROWS: Final = 5


class Drill(NamedTuple):
    """
    What is drilled.

    Attributes:
        algorithm: The moves.
        htm: How many they are.
        times: Reps to do, 0 for no limit.
        duration: Seconds it lasts, 0 for no limit.
        cubed: Whether a cube tells the reps.

    """

    algorithm: str
    htm: int
    times: int = 0
    duration: int = 0
    cubed: bool = False


class Rep(NamedTuple):
    """
    A rep that is over, its times in nanoseconds.

    Attributes:
        rank: Its rank in the session.
        time: Time it took.
        tps: Turns per second.
        fluency: Its fluency, 0 when nothing measured it.
        delta: Time lost on the one before, None without one.
        first: Time of the first rep shown, the scale of the bars.

    """

    rank: int
    time: int
    tps: float
    fluency: int = 0
    delta: int | None = None
    first: int = 0


# What is drilled


def drill_facts(view: Drill) -> list[tuple[str, str]]:
    """
    Tell the limits of a drill.

    Args:
        view: The drill.

    Returns:
        Each label and its value.

    """
    minutes, seconds = divmod(view.duration, 60)
    limit = f'{ minutes }:{ seconds:02d}' if minutes else f'{ seconds }s'

    return [
        ('Reps', str(view.times or 'no limit')),
        ('Time limit', limit if view.duration else 'none'),
    ]


def draw_drill(
        view: Drill, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw what is drilled.

    Args:
        view: The drill.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    return frame(
        theme,
        paint(theme, ('Drill ', 'bold text'), (view.algorithm, 'text')),
        sheet(
            theme,
            [
                (label, paint(theme, (value, 'text')))
                for label, value in drill_facts(view)
            ],
            inner(width),
        ),
        width, dot='driller',
        state=paint(theme, (f'{ view.htm } HTM', 'htm')),
        # By hand, the keys tell it
        foot=paint(theme, (
            'Execute the algorithm on the cube to time the rep', 'dim',
        )) if view.cubed else '',
    )


def plain_drill(view: Drill) -> list[str]:
    """
    Write what is drilled for a file.

    Args:
        view: The drill.

    Returns:
        A line a fact.

    """
    return [
        plain_heading('drill', view.algorithm, f'{ view.htm } HTM'),
        *plain_sheet(drill_facts(view)),
    ]


# The reps


def spell_delta(delta: int | None) -> tuple[str, str]:
    """
    Tell what a rep lost on the one before.

    Args:
        delta: Nanoseconds, None without a rep before.

    Returns:
        The seconds, signed unless they round to nothing, and the name of
        their colour.

    """
    if delta is None:
        return '', 'dim'

    text = f'{ delta / SECOND:+.2f}'
    if not float(text):
        return text[1:], 'dim'

    return text, 'bad' if delta > 0 else 'good'


def rep_cells(view: Rep) -> list[tuple[str, str]]:
    """
    Tell what a rep is worth.

    Args:
        view: The rep.

    Returns:
        Its cells and the name of their colour, empty without a value.

    """
    return [
        (f'#{ view.rank:03d}', 'dim'),
        (format_time(view.time).strip(), 'bold text'),
        spell_delta(view.delta),
        (f'{ view.tps:.2f}', 'tps'),
        (f'{ view.fluency }%', fluency_tone(view.fluency))
        if view.fluency else ('', 'dim'),
    ]


def rep_line(
        theme: TerminalTheme, cells: list[tuple[str, str]], width: int,
) -> Text:
    """
    Lay the cells of a rep out, under the body of the frame above.

    Args:
        theme: The theme to take the colours from.
        cells: The cells and the name of their colour.
        width: Columns of the screen.

    Returns:
        The line, a value wider than its column pushing the next ones.

    """
    return Text.assemble(
        GAP if width >= STANDARD_WIDTH else '',
        Text(GAP).join(
            align(paint(theme, cell), size, right=True)
            for cell, (_, size) in zip(cells, REP_COLUMNS, strict=True)
        ),
    )


def draw_rep_titles(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Draw the titles of the reps, once above them all.

    Args:
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The line.

    """
    return [rep_line(theme, [(name, 'dim') for name, _ in REP_COLUMNS], width)]


def draw_rep(view: Rep, theme: TerminalTheme, width: int) -> list[Text]:
    """
    Draw a rep, its time next to the one of the first.

    Args:
        view: The rep.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    cells = [(text or NOTHING, colour) for text, colour in rep_cells(view)]
    line = rep_line(theme, cells, width)
    room = min(
        LONGEST_BAR, width - (width >= STANDARD_WIDTH) * len(GAP)
        - line.cell_len - len(GAP),
    )
    if room >= SHORTEST_BAR and view.first:
        line.append(GAP).append_text(bar(
            theme, view.time / view.first * FIRST_SHARE, room, 'dim',
            back=False,
        ))
        line.rstrip()

    return wrap(line, width)


def plain_cells(cells: list[str]) -> str:
    """
    Lay a line of the reps out for a file, where they come alone as well.

    Args:
        cells: The cells.

    Returns:
        The line.

    """
    return GAP.join(
        (cell or NOTHING_PLAIN).rjust(size)
        for cell, (_, size) in zip(cells, REP_COLUMNS, strict=True)
    )


def plain_rep_titles() -> list[str]:
    """
    Write the titles of the reps for a file.

    Returns:
        The line.

    """
    return [plain_cells([name for name, _ in REP_COLUMNS])]


def plain_rep(view: Rep) -> list[str]:
    """
    Write a rep for a file.

    Args:
        view: The rep.

    Returns:
        The line.

    """
    return [plain_cells([text for text, _ in rep_cells(view)])]


# Once it is over


def summary_facts(stats: DrillStatistics) -> list[tuple[str, str]]:
    """
    Tell how much was drilled.

    Args:
        stats: The figures of the reps.

    Returns:
        Each label and its value, the moves being left out when unknown.

    """
    return [
        ('Reps', str(stats.total)),
        *([('Moves', str(stats.total_moves))] if stats.total_moves else []),
        ('Time', format_time(stats.total_time, allow_dnf=False)),
    ]


def summary_rows(
        stats: DrillStatistics,
) -> list[tuple[str, str, tuple[str, str, str]]]:
    """
    Tell the mean, the best and the worst of each figure.

    Args:
        stats: The figures of the reps.

    Returns:
        A name, its colour, then a time, a speed and a fluency, the last
        one empty when nothing measured it.

    """
    return [
        (name, colour, (
            format_time(time).strip(), f'{ tps:.2f}',
            f'{ fluency }%' if fluency else '',
        ))
        for name, colour, time, tps, fluency in (
            ('Mean', 'text',
             stats.mean, stats.mean_tps, stats.mean_fluency),
            ('Best', 'good',
             stats.best, stats.best_tps, stats.best_fluency),
            ('Worst', 'bad',
             stats.worst, stats.worst_tps, stats.worst_fluency),
        )
    ]


def draw_drill_summary(
        stats: DrillStatistics,
        algorithm: str,
        theme: TerminalTheme,
        width: int,
) -> list[Text]:
    """
    Draw what the reps were worth, and how they went.

    Args:
        stats: The figures of the reps.
        algorithm: What was drilled.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    room = inner(width)
    # By hand no rep has a fluency
    shown = len(SUMMARY_COLUMNS) - (not stats.mean_fluency)
    rows = [
        [
            paint(theme, (name, colour)), paint(theme, (time, colour)),
            paint(theme, (tps, 'tps')), paint(theme, (fluency, colour)),
        ][:shown]
        for name, colour, (time, tps, fluency) in summary_rows(stats)
    ]

    size = (room - GRAPH_GAP) // 2 if room >= TWO_GRAPHS else room
    graphs = [
        [
            *section(theme, title, size),
            *trend_graph(
                theme, [Series(title, colour, values)], size,
                rows=GRAPH_ROWS, digits=2, mean=mean, unit=unit,
            ),
        ]
        for title, colour, values, mean, unit in (
            ('Rep times', 'accent',
             [time / SECOND or None for time in stats.stack_time],
             stats.mean / SECOND, 's'),
            ('Turns per second', 'tps', stats.rep_tps, stats.mean_tps, 'TPS'),
        )
    ]

    return frame(
        theme,
        paint(theme, ('Drill summary ', 'bold text'), (algorithm, 'text')),
        [
            *sheet(
                theme,
                [
                    (label, paint(theme, (value, 'text')))
                    for label, value in summary_facts(stats)
                ],
                room,
            ),
            Text(),
            *table(theme, SUMMARY_COLUMNS[:shown], rows, room),
            Text(),
            *beside(graphs, room, GRAPH_GAP),
        ],
        width, colour='accent',
    )


def plain_drill_summary(stats: DrillStatistics, algorithm: str) -> list[str]:
    """
    Write what the reps were worth for a file, which has them already.

    Args:
        stats: The figures of the reps.
        algorithm: What was drilled.

    Returns:
        A line a figure.

    """
    return [
        plain_heading('drill', algorithm, 'summary'),
        *plain_sheet(summary_facts(stats)),
        '',
        *plain_table(SUMMARY_COLUMNS, [
            [name, *figures] for name, _, figures in summary_rows(stats)
        ]),
    ]
