"""Screen of the solves found: a row each, its scramble next to it."""
from collections.abc import Sequence
from dataclasses import replace
from typing import Final
from typing import Literal
from typing import NamedTuple

from rich.text import Text

from term_timer.annotations import ListedSolve
from term_timer.annotations import ListingReport
from term_timer.constants import DNF
from term_timer.formatter import cube_name
from term_timer.formatter import format_term_timer_session_url
from term_timer.formatter import format_time
from term_timer.formatter import local_date
from term_timer.formatter import plural
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.table import GAPS
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import Under
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.table import total
from term_timer.interface.design.bricks.text import STANDARD_WIDTH
from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import linked
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme

COLUMNS: Final = (
    Column('#', right=True), Column('Time', right=True), Column('Date'),
    Column(''), Column('Scramble'),
)
FLAG: Final = 3

# Tells that a solve has a comment, which ``detail`` gives
COMMENTED: Final = '✎'

# Signs of the best and of the worst, those of a gap won or lost
SIGNS: Final = {'best': '▲', 'worst': '▼'}

# Columns left empty before a scramble under its row
INDENT: Final = 6

# Scrambles are next to their solves while one in so many is folded at most
FOLDED: Final = 10

Extreme = Literal['', 'best', 'worst']


class Search(NamedTuple):
    """What was asked: where, what for, and in which order."""

    note: str
    filters: Sequence[str] = ()
    sort: str = 'date'
    limit: int = 0


def spell_count(report: ListingReport, search: Search) -> str:
    """
    Tell which solves are listed, among how many.

    Returns:
        The count, such as ``last 12 of 1197``.

    """
    matched, shown = report['matched'], len(report['solves'])
    by_time = search.sort == 'time'

    if shown < matched:
        first, last = ('fastest', 'slowest') if by_time else ('last', 'first')
        name = first if search.limit > 0 else last
        matching = ' matching' if search.filters else ''
        return f'{ name } { shown } of { matched }{ matching }'

    order = ' by time' if by_time else ''
    if search.filters:
        return f'{ matched } matching of { report["total"] }{ order }'

    return f'{ plural(matched, "solve") }{ order }'


def extreme(solve: ListedSolve, report: ListingReport) -> Extreme:
    """
    Tell whether a solve is the best or the worst of all, listed or not.

    Returns:
        Its place, nothing for a DNF nor for a lone solve.

    """
    if report['total'] < 2 or not solve['final_time']:
        return ''
    if solve['final_time'] == report['best']:
        return 'best'

    return 'worst' if solve['final_time'] == report['worst'] else ''


def draw_flag(
        solve: ListedSolve, place: Extreme, theme: TerminalTheme,
) -> Text:
    """
    Tell what is particular to a solve.

    Returns:
        Its penalty, its place and whether it has a comment.

    """
    flag = solve['flag']
    parts = []
    if flag:
        parts.append(paint(
            theme, (flag, 'dnf' if flag == DNF else 'plus-two'),
        ))
    if place:
        parts.append(paint(
            theme, (SIGNS[place], 'best' if place == 'best' else 'bad'),
        ))
    if solve['comment']:
        parts.append(paint(theme, (COMMENTED, 'comment')))

    return Text(' ').join(parts)


def draw_rows(
        report: ListingReport, theme: TerminalTheme, *, century: bool,
) -> list[list[Text]]:
    """
    Draw the cells of each solve.

    Args:
        report: The solves found.
        theme: The theme to take the colours from.
        century: Whether the year has its four digits.

    Returns:
        The cells, one per column.

    """
    rows = []
    for solve in report['solves']:
        place = extreme(solve, report)
        colour = {'': 'text', 'best': 'best', 'worst': 'bad'}[place]
        page = format_term_timer_session_url(
            report['cube_size'], solve['session'],
        )
        date = local_date(solve['date'])
        rows.append([
            linked(theme, f'#{ solve["rank"] }', f'{ page }{ solve["id"] }/'),
            paint(theme, (format_time(solve['time']).strip(), colour)),
            paint(theme, (date if century else date[2:], 'dim')),
            draw_flag(solve, place, theme),
            paint(theme, (solve['scramble'], 'scramble')),
        ])

    return rows


def scramble_room(
        rows: Sequence[Sequence[Text]],
        width: int,
        columns: Sequence[Column] = COLUMNS,
) -> int:
    """
    Look for the room of the scrambles next to their solves.

    A few of them may be far longer than the others: they are folded
    rather than sending them all under their rows.

    Args:
        rows: The cells of each solve, the scramble being the last one.
        width: Columns available.
        columns: The columns of these cells.

    Returns:
        The columns of the scrambles, 0 when too many would be folded.

    """
    *others, scrambles = zip(*rows, strict=True)
    widths = [
        max(cell.cell_len for cell in cells) for cells in others
    ]
    taken = total([
        max(size, len(column.title))
        for size, column in zip(widths, columns[:-1], strict=True) if size
    ], GAPS[1])
    room = width - taken - GAPS[1]
    folded = sum(1 for scramble in scrambles if scramble.cell_len > room)

    return room if folded * FOLDED <= len(rows) else 0


def draw_listing(
        report: ListingReport,
        search: Search,
        theme: TerminalTheme,
        width: int,
) -> list[Text]:
    """
    Draw the solves found, scrambles under their rows when room is short.

    Args:
        report: The solves found.
        search: What was asked.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    if not report['matched']:
        return message(
            theme, 'none',
            paint(theme, (nothing_found(search), 'text')), width,
        )

    room = inner(width)
    # The century leaves when room is short
    century = width >= STANDARD_WIDTH
    rows = draw_rows(report, theme, century=century)
    beside = scramble_room(rows, room)
    if not beside and century:
        shorter = draw_rows(report, theme, century=False)
        beside = scramble_room(shorter, room)
        if beside:
            rows = shorter

    flagged = any(row[FLAG] for row in rows)
    columns = [
        column for index, column in enumerate(COLUMNS[:-1])
        if index != FLAG or flagged
    ]
    if beside:
        columns.append(replace(COLUMNS[-1], fold=beside))
    body: list[Sequence[Content] | Under] = []
    for row in rows:
        cells = [
            cell for index, cell in enumerate(row)
            if index != FLAG or flagged
        ]
        body.append(cells)
        if not beside:
            scramble = cells.pop()
            if scramble:
                body.append(Under(scramble, INDENT))

    foot = [paint(theme, (hold(spell_count(report, search)), 'text'))]
    foot.extend(
        paint(theme, (hold(one), 'accent')) for one in search.filters
    )
    foot.append(paint(theme, (search.note, 'dim')))

    return frame(
        theme,
        paint(
            theme, ('Solves', 'bold text'),
            (f' { cube_name(report["cube_size"]) }', 'dim'),
        ),
        table(theme, columns, body, room),
        width,
        foot=paint(theme, (' · ', 'dim')).join(foot),
        colour='accent',
    )


def nothing_found(search: Search) -> str:
    """
    Say that no solve matches, and what was looked for.

    Returns:
        The sentence.

    """
    return (
        f'No solves match the filters: { ", ".join(search.filters) } '
        f'({ search.note }).'
    )


def plain_listing(report: ListingReport, search: Search) -> list[str]:
    """
    Write the solves found for a file, with their comments.

    Args:
        report: The solves found.
        search: What was asked.

    Returns:
        A line a solve, under the titles.

    """
    if not report['matched']:
        return [nothing_found(search)]

    rows = []
    for solve in report['solves']:
        flags = [solve['flag'], extreme(solve, report)]
        rows.append([
            str(solve['rank']),
            format_time(solve['time']),
            local_date(solve['date']),
            ' '.join(filter(None, flags)),
            solve['scramble'],
            solve['comment'],
        ])

    return [
        plain_heading(
            'list', cube_name(report['cube_size']), search.note,
            *search.filters, spell_count(report, search),
        ),
        *plain_table(
            [
                *COLUMNS[:FLAG], Column('Flag'),
                *COLUMNS[FLAG + 1:], Column('Comment'),
            ],
            rows,
        ),
    ]
