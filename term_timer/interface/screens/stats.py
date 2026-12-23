"""Screen of the statistics: figures, averages, extremes, distribution."""
from collections.abc import Sequence
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.annotations import SummaryReport
from term_timer.constants import DNF
from term_timer.constants import SECOND
from term_timer.formatter import cube_name
from term_timer.formatter import format_duration
from term_timer.formatter import format_edge
from term_timer.formatter import format_time
from term_timer.interface.design.bricks.bar import bar
from term_timer.interface.design.bricks.beside import beside
from term_timer.interface.design.bricks.curve import Series
from term_timer.interface.design.bricks.curve import curve
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.frame import section
from term_timer.interface.design.bricks.sheet import sheet
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import STANDARD_WIDTH
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_sheet
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme

# Width from which the shape of the times has a frame of its own
LARGE_WIDTH: Final = 120

# Solves drawn in the curve, and its lines
RECENT: Final = 60
CURVE_ROWS: Final = 4

COLUMN_GAP: Final = '  '


class Average(NamedTuple):
    """A rolling average, its last value and its best one."""

    token: str
    value: int
    best: int

    @property
    def label(self) -> str:
        """Its name, as ``Ao5``."""
        return self.token.capitalize()


class Extreme(NamedTuple):
    """The best or the worst time, alone and as a mean of three."""

    label: str
    colour: str
    single: int
    three_label: str
    three: int | None


class Slice(NamedTuple):
    """Times next to each other, their shares in percent."""

    edge: str
    solves: int
    share: float
    cumulated: float


def averages(report: SummaryReport) -> list[Average]:
    """
    Read the rolling averages of a report.

    Returns:
        The averages there are enough solves for.

    """
    return [
        Average(
            f'{ series["kind"] }{ series["size"] }',
            series['value'], series['best'],
        )
        for series in report['series']
    ]


def extremes(report: SummaryReport) -> list[Extreme]:
    """
    Read the best and the worst of a report.

    Returns:
        Both, nothing for a lone solve, which is neither.

    """
    if report['total'] < 2:
        return []

    mb3, mw3 = report['mb3'], report['mw3']
    if mb3 is None or mw3 is None:
        mb3 = mw3 = None

    return [
        Extreme('Best', 'best', report['best'], 'MB3', mb3),
        Extreme('Worst', 'bad', report['worst'], 'MW3', mw3),
    ]


def slices(report: SummaryReport) -> list[Slice]:
    """
    Read how the times are spread.

    Returns:
        The slices holding a time, nothing for a lone solve.

    """
    rows = report['distribution']
    if report['total'] < 2 or not rows:
        return []

    highest = max(row['edge'] for row in rows)
    decimals = int(any(row['edge'] != int(row['edge']) for row in rows))

    found = []
    cumulated = 0
    for row in rows:
        cumulated += row['count']
        found.append(Slice(
            format_edge(row['edge'], highest, decimals), row['count'],
            row['count'] / report['total'] * 100,
            cumulated / report['total'] * 100,
        ))

    return found


def facts(report: SummaryReport) -> list[tuple[str, str]]:
    """
    Tell the figures of the whole.

    Mean, median and standard deviation are dropped below two valid
    times: they only repeat the total time of a lone solve.

    Returns:
        Each label and its value.

    """
    pairs = [
        ('Total', solves_done(report)),
        ('Time', clock(report['time'])),
    ]
    if report['total'] - report['dnf'] >= 2:
        pairs.extend((
            ('Mean', clock(report['mean'])),
            ('Median', clock(report['median'])),
            ('Stdev', format_time(report['stdev'], allow_dnf=False)),
        ))

    return pairs


def solves_done(report: SummaryReport) -> str:
    """
    Count the solves, those with a time first when some have none.

    Returns:
        A number, or two of them.

    """
    total, dnf = report['total'], report['dnf']

    return f'{ total - dnf }/{ total }' if dnf else str(total)


def clock(time: int) -> str:
    """
    Spell a time in a cell, which is aligned by its table.

    Returns:
        The time, DNF for none.

    """
    return format_time(time).strip()


def distance(value: int | None, reference: int) -> str:
    """
    Tell how far a time is from another one.

    Returns:
        Signed seconds, nothing when one of both is a DNF or is missing.

    """
    if not value or not reference:
        return ''

    delta = value - reference
    sign = '+' if delta > 0 else ''

    return f'{ sign }{ format_duration(delta) }'


def draw_averages(
        report: SummaryReport, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the table of the averages.

    Returns:
        The lines, none when the solves are too few.

    """
    rows = []
    for average in averages(report):
        away = distance(average.value, average.best)
        reached = bool(away) and average.value == average.best
        colour = average.token if average.token in theme else 'average'
        rows.append([
            paint(theme, (average.label, colour)),
            paint(theme, (
                clock(average.value), 'bold text' if average.value else 'dnf',
            )),
            paint(theme, (
                clock(average.best), 'text' if average.best else 'dnf',
            )),
            paint(theme, ('best', 'best') if reached else (away, 'bad')),
        ])
    if not rows:
        return []

    return table(
        theme,
        [
            Column('Average'), Column('Current', right=True),
            Column('Best', right=True), Column('Gap', right=True),
        ],
        rows, width,
    )


def draw_extremes(
        report: SummaryReport, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the table of the best and of the worst.

    Returns:
        The lines, none for a lone solve.

    """
    found = extremes(report)
    if not found:
        return []

    columns = [Column('Extreme'), Column('Single', right=True)]
    rows = [
        [
            paint(theme, (extreme.label, extreme.colour)),
            paint(theme, (
                clock(extreme.single),
                extreme.colour if extreme.single else 'dnf',
            )),
        ]
        for extreme in found
    ]
    if found[0].three is not None:
        columns.extend((
            Column(''), Column('Of three', right=True),
            Column('Gap', right=True),
        ))
        for row, extreme in zip(rows, found, strict=True):
            three = extreme.three or 0
            away = distance(three, extreme.single)
            row.extend((
                paint(theme, (extreme.three_label, 'dim')),
                paint(theme, (clock(three), 'text' if three else 'dnf')),
                paint(theme, (away, 'good' if away[:1] == '-' else 'bad')),
            ))

    return table(theme, columns, rows, width)


def draw_distribution(
        report: SummaryReport, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw how the times are spread, the longest bar being the most common.

    Returns:
        The lines, none for a lone solve.

    """
    found = slices(report)
    if not found:
        return []

    most = max(one.solves for one in found)
    texts = [
        (
            one.edge, str(one.solves),
            f'{ one.share:.2f}%', f'{ one.cumulated:.2f}%',
        )
        for one in found
    ]
    sizes = [
        max(len(text) for text in column)
        for column in zip(*texts, strict=True)
    ]
    room = width - sum(sizes) - len(COLUMN_GAP) * len(sizes)

    lines = section(theme, 'Distribution', width)
    for one, (edge, count, share, cumulated) in zip(found, texts, strict=True):
        lines.append(Text(COLUMN_GAP).join((
            align(paint(theme, (edge, 'dim')), sizes[0]),
            align(paint(theme, (count, 'bold text')), sizes[1], right=True),
            bar(theme, one.solves / most, room, 'bar', back=False),
            align(paint(theme, (share, 'text')), sizes[2], right=True),
            align(paint(theme, (cumulated, 'dim')), sizes[3], right=True),
        )))

    return lines


def draw_recent(
        times: Sequence[int], theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the last times, the fastest ones at the top.

    Args:
        times: Nanoseconds of each solve, 0 for a DNF.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none below two times: a point alone has no trend.

    """
    last = [time / SECOND if time else None for time in times[-RECENT:]]
    if sum(value is not None for value in last) < 2:
        return []

    drawn = curve(
        theme, [Series('Time', 'accent', last)], width,
        rows=CURVE_ROWS, invert=True,
    )

    return [
        *section(
            theme, f'Last { len(last) }', width,
            paint(theme, ('up is faster', 'dim')),
        ),
        *(drawn.lines if drawn else ()),
    ]


def draw_stats(  # ruff: ignore[too-many-parameters, too-many-positional-parameters]
        report: SummaryReport,
        title: str,
        note: str,
        times: Sequence[int],
        theme: TerminalTheme,
        width: int,
        noun: str = 'solve',
) -> list[Text]:
    """
    Draw statistics, in two frames on a large screen.

    Args:
        report: The figures.
        title: What they are about.
        note: Where the solves come from, empty to tell nothing.
        times: Nanoseconds of each solve, 0 for a DNF. Their curve is only
            drawn on a large screen.
        theme: The theme to take the colours from.
        width: Columns available.
        noun: What one of the solves is called.

    Returns:
        The lines, none wider than asked.

    """
    heading = paint(
        theme, (title, 'bold text'),
        (f' { cube_name(report["cube_size"]) }', 'dim'),
    )
    plural_mark = '' if report['total'] == 1 else 's'
    foot = paint(
        theme, (f'{ note } · ' if note else '', 'dim'),
        (hold(f'{ solves_done(report) } { noun }{ plural_mark }'), 'text'),
    )
    # A lone solve has no shape
    large = width >= LARGE_WIDTH and bool(slices(report))
    left = (width - 1) // 2 if large else width
    sides = width >= STANDARD_WIDTH
    room = inner(left, sides=sides)

    pairs = [
        (
            label,
            paint(theme, (value, 'bold text' if label == 'Total' else 'text')),
        )
        for label, value in facts(report)
    ]
    if report['dnf']:
        label, value = pairs[0]
        pairs[0] = (
            label, paint(theme, value, (f' { report["dnf"] } { DNF }', 'dnf')),
        )
    blocks = [
        sheet(theme, pairs, room),
        beside(
            [
                draw_averages(report, theme, room),
                draw_extremes(report, theme, room),
            ],
            room,
        ),
    ]
    if not large:
        blocks.append(draw_distribution(report, theme, room))
        return frame(
            theme, heading, stacked(blocks), width,
            foot=foot, colour='accent', sides=sides,
        )

    right = width - left - 1
    room = inner(right, sides=sides)
    figures = stacked(blocks)
    shape = stacked([
        draw_distribution(report, theme, room),
        draw_recent(times, theme, room),
    ])
    height = max(len(figures), len(shape))
    figures += [Text()] * (height - len(figures))
    shape += [Text()] * (height - len(shape))

    return beside(
        [
            frame(
                theme, heading, figures, left, colour='accent', sides=sides,
            ),
            frame(
                theme, paint(theme, ('Shape', 'text')), shape, right,
                foot=foot, dot=None, sides=sides,
            ),
        ],
        width, gap=1,
    )


def stacked(blocks: Sequence[Sequence[Text]]) -> list[Text]:
    """
    Put blocks one under the other, a blank line between two.

    Returns:
        The lines of the blocks that have some.

    """
    lines: list[Text] = []
    for block in blocks:
        if block:
            lines += [Text(), *block] if lines else block

    return lines


def plain_stats(
        command: str, report: SummaryReport, note: str,
) -> list[str]:
    """
    Write statistics for a file, a table a kind of figures.

    Args:
        command: What the figures are about.
        report: The figures.
        note: Where the solves come from, empty to tell nothing.

    Returns:
        The lines.

    """
    details = [cube_name(report['cube_size']), *([note] if note else [])]
    blocks = [plain_sheet(facts(report))]

    if found := averages(report):
        blocks.append(plain_table(
            [
                Column('Average'), Column('Current', right=True),
                Column('Best', right=True), Column('Gap', right=True),
            ],
            [
                [
                    average.label, clock(average.value), clock(average.best),
                    distance(average.value, average.best),
                ]
                for average in found
            ],
        ))
    if ends := extremes(report):
        blocks.append(plain_table(
            [
                Column('Extreme'), Column('Single', right=True),
                Column('Of three', right=True), Column('Gap', right=True),
            ],
            [
                [
                    end.label, clock(end.single),
                    '' if end.three is None else clock(end.three),
                    distance(end.three, end.single),
                ]
                for end in ends
            ],
        ))
    if spread := slices(report):
        blocks.append(plain_table(
            [
                Column('From'), Column('Solves', right=True),
                Column('Share', right=True), Column('Cumulated', right=True),
            ],
            [
                [
                    one.edge, str(one.solves),
                    f'{ one.share:.2f}%', f'{ one.cumulated:.2f}%',
                ]
                for one in spread
            ],
        ))

    first, *others = blocks

    return [
        plain_heading(command, *details),
        *first,
        *(line for block in others for line in ('', *block)),
    ]
