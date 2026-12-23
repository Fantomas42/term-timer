"""Screen of the attempts made on one scramble, the oldest first."""
from collections.abc import Sequence
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.constants import DNF
from term_timer.constants import PLUS_TWO
from term_timer.formatter import cube_name
from term_timer.formatter import format_time
from term_timer.formatter import local_date
from term_timer.formatter import plural
from term_timer.interface.design.bricks.bar import bar
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import linked
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.listing import SIGNS
from term_timer.interface.screens.listing import Extreme

# Columns of the longest bar, and the ones under which none is drawn
LONGEST: Final = 40
SHORTEST: Final = 7

COLUMN_GAP: Final = '  '


class Attempt(NamedTuple):
    """
    An attempt.

    Attributes:
        rank: Its rank among the ones made on the scramble, from 1.
        time: Its time in nanoseconds, penalty included, 0 for a DNF.
        date: When it was made, in epoch seconds.
        flag: Its penalty.
        url: Its page, empty when it has none.

    """

    rank: int
    time: int
    date: int
    flag: str = ''
    url: str = ''


class AttemptsView(NamedTuple):
    """
    Attempts, and the command telling more about one of them.

    Attributes:
        cube_size: The cube.
        attempts: The attempts, one at least.
        command: What shows them, empty when nothing can read them again.

    """

    cube_size: int
    attempts: Sequence[Attempt]
    command: str = ''

    def place(self, attempt: Attempt) -> Extreme:
        """
        Tell whether an attempt is the best or the worst of all.

        Args:
            attempt: One of the attempts.

        Returns:
            Its place, nothing for a DNF nor for a lone attempt.

        """
        if len(self.attempts) < 2 or not attempt.time:
            return ''

        times = [other.time for other in self.attempts if other.time]
        if attempt.time == min(times):
            return 'best'

        return 'worst' if attempt.time == max(times) else ''


def draw_attempts(
        view: AttemptsView, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the attempts, their times being compared by a bar.

    The scramble is not told: they all have the same.

    Args:
        view: The attempts.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    rows = []
    for attempt in view.attempts:
        place = view.place(attempt)
        colour = {'': 'text', 'best': 'best', 'worst': 'bad'}[place]
        rank = f'#{ attempt.rank }'
        signs = []
        if attempt.flag == PLUS_TWO:
            signs.append(paint(theme, (PLUS_TWO, 'plus-two')))
        if place:
            signs.append(paint(theme, (SIGNS[place], colour)))
        rows.append((
            linked(theme, rank, attempt.url) if attempt.url
            else paint(theme, (rank, 'link')),
            paint(theme, (
                format_time(attempt.time).strip(),
                colour if attempt.time else 'dnf',
            )),
            Text(' ').join(signs),
            paint(theme, (local_date(attempt.date), 'dim')),
        ))

    sizes = [
        max(cell.cell_len for cell in column)
        for column in zip(*rows, strict=True)
    ]
    used = [index for index, size in enumerate(sizes) if size]
    room = min(LONGEST, inner(width) - sum(
        sizes[index] + len(COLUMN_GAP) for index in used
    ))
    slowest = max(attempt.time for attempt in view.attempts)
    # A lone time is compared to nothing
    compared = sum(1 for attempt in view.attempts if attempt.time) > 1

    body = []
    for attempt, row in zip(view.attempts, rows, strict=True):
        cells = [
            align(row[index], sizes[index], right=index < 2) for index in used
        ]
        if compared and room >= SHORTEST:
            cells.append(bar(
                theme, attempt.time / slowest, room,
                'best' if view.place(attempt) == 'best' else 'dim',
                back=False,
            ))
        line = Text(COLUMN_GAP).join(cells)
        line.rstrip()
        body.append(line)

    foot = Text()
    if view.command:
        foot = paint(
            theme, ('detail: ', 'dim'),
            (hold(f'{ view.command } -n { len(rows) }'), 'link'),
        )

    return frame(
        theme, paint(theme, ('Attempts', 'bold text')), body, width,
        foot=foot, dot='dim',
    )


def plain_attempts(view: AttemptsView) -> list[str]:
    """
    Write the attempts for a file.

    Args:
        view: The attempts.

    Returns:
        A line an attempt, under the titles.

    """
    rows = []
    for attempt in view.attempts:
        flags = [
            '' if attempt.flag == DNF else attempt.flag, view.place(attempt),
        ]
        rows.append([
            str(attempt.rank), format_time(attempt.time),
            local_date(attempt.date), ' '.join(filter(None, flags)),
        ])

    return [
        plain_heading(
            'attempts', cube_name(view.cube_size),
            plural(len(rows), 'attempt'),
        ),
        *plain_table(
            [
                Column('#', right=True), Column('Time', right=True),
                Column('Date'), Column('Flag'),
            ],
            rows,
        ),
    ]
