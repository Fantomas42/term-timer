"""An attempt that is over: what it is worth, and what to do of it."""
from collections.abc import Sequence
from typing import Any
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.constants import COMMANDS
from term_timer.constants import DNF
from term_timer.constants import PLUS_TWO
from term_timer.constants import SECOND
from term_timer.constants import SolveFlag
from term_timer.formatter import format_duration
from term_timer.formatter import format_time
from term_timer.interface.design.bricks.frame import compact
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.row import row
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.table import table
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import linked
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_sheet
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.race import outrun
from term_timer.interface.series import record_name
from term_timer.interface.series import series_label
from term_timer.solve import Solve

GAP: Final = '  '

NOTHING: Final = '—'

GESTURES: Final = (
    'Cube commands are two moves that undo each other. With the gyroscope, '
    'turning the cube upside down and back at once saves too.'
)

# A value, in parts of one colour each
type Parts = list[tuple[str, str]]


class Figures(NamedTuple):
    """
    What the moves of an attempt tell.

    Attributes:
        measures: Each measure and the name of its colour.
        page: Name of the page playing the attempt again.
        url: Its address.

    """

    measures: Sequence[tuple[str, str]]
    page: str
    url: str


class Record(NamedTuple):
    """A record broken: ``single`` or the token of an average, its times."""

    kind: str
    value: int
    previous: int


class Projection(NamedTuple):
    """
    What the next attempt can do to an average.

    Attributes:
        size: Size of the average.
        best: The best it can become, 0 for a DNF, None when unknown.
        worst: The worst it can become, likewise.
        target: Time giving a new best, ``any`` when they all do, None when
            none does.

    """

    size: int
    best: int | None
    worst: int | None
    target: int | str | None


class Result(NamedTuple):
    """
    What an attempt is worth, its times in nanoseconds.

    Attributes:
        title: What the attempt is called.
        time: Its time, without any penalty.
        flag: Its penalty.
        delta: Gap with the attempt before it, None for the first one.
        averages: Token and value of each average, 0 for a DNF.
        records: The records it broke.
        projections: What the next one can do.
        figures: What its moves tell, None without them.
        target: The time it had to beat, None when nothing is raced.

    """

    title: str
    time: int
    flag: SolveFlag = ''
    delta: int | None = None
    averages: Sequence[tuple[str, int]] = ()
    records: Sequence[Record] = ()
    projections: Sequence[Projection] = ()
    figures: Figures | None = None
    target: int | None = None

    @property
    def final(self) -> int:
        """The time that counts, its penalty included, 0 for a DNF."""
        if self.flag == DNF:
            return 0

        return self.time + (2 * SECOND if self.flag == PLUS_TWO else 0)


def read_result(
        title: str,
        solve: Solve,
        stats: dict[str, Any],
        records: list[dict[str, Any]],
        figures: Figures | None,
) -> Result:
    """
    Read what the daemon tells of an attempt.

    Args:
        title: What the attempt is called.
        solve: The attempt.
        stats: The averages, this attempt included.
        records: The records it broke.
        figures: What its moves tell.

    Returns:
        What to show of it. A failure on a cube has nothing to compare.

    """
    result = Result(title, solve.time, solve.flag, figures=figures)
    if solve.flag == DNF and solve.advanced:
        return result

    return result._replace(
        delta=stats['delta'],
        averages=[
            (f'{ line["kind"] }{ line["size"] }', line['value'])
            for line in stats['series']
        ],
        records=[
            Record(line['kind'], line['value'], line['previous'])
            for line in records
        ],
        projections=[
            Projection(
                line['size'], line['best'], line['worst'], line['target'],
            )
            for line in stats['projections']
        ],
    )


def clock(value: int | None) -> str:
    """
    Spell a time.

    Args:
        value: The time, 0 for a DNF, None when there is none.

    Returns:
        The time, without any blank around.

    """
    return NOTHING if value is None else format_time(value).strip()


def gap(delta: int) -> tuple[str, str]:
    """
    Spell a gap between two times.

    Args:
        delta: The gap, under zero when it is faster.

    Returns:
        The gap in seconds, signed, and the name of its colour.

    """
    if delta > 0:
        return f'+{ format_duration(delta) }', 'bad'

    return format_duration(delta), 'good' if delta else 'dim'


def duration(result: Result) -> Parts:
    """
    Tell the time of an attempt, its penalty included.

    Args:
        result: The attempt.

    Returns:
        The time that counts, then the one that was measured.

    """
    time = clock(result.time)
    if result.flag == DNF:
        return [(DNF, 'bold bad'), (f' ({ time })', 'dim')]
    if result.flag == PLUS_TWO:
        return [
            (clock(result.final), 'bold text'),
            (f' = { time } ', 'dim'), (PLUS_TWO, 'bold caution'),
        ]

    return [(time, 'bold text')]


def broken(record: Record) -> Parts:
    """
    Tell a record, and the one it replaces.

    Args:
        record: The record.

    Returns:
        Its name, its time and the former one.

    """
    delta, colour = gap(record.value - record.previous)

    return [
        (record_name(record.kind)[1], 'bold good'),
        (f' { clock(record.value) }', 'bold good'), (f' { delta }', colour),
        (f' was { clock(record.previous) }', 'dim'),
    ]


def raced(result: Result, target: int) -> Parts:
    """
    Tell the time to beat, and who wins.

    Args:
        result: The attempt.
        target: That time.

    Returns:
        The time, the word and the gap, which a DNF does not have.

    """
    word, colour = outrun(result.final, target)
    parts = [(clock(target), 'text'), (f'  { word }', f'bold { colour }')]
    if result.final:
        parts.append((
            f' { gap(result.final - target)[0] }', f'bold { colour }',
        ))

    return parts


def reach(projection: Projection) -> list[Parts]:
    """
    Tell what the next attempt can do to an average.

    Args:
        projection: The average.

    Returns:
        What it can become, then the time to beat if there is one.

    """
    found: list[Parts] = [[
        (clock(projection.best), 'text'), (' to ', 'dim'),
        (clock(projection.worst), 'text'),
    ]]
    if projection.target == 'any':
        found.append([('PB any', 'bold good')])
    elif isinstance(projection.target, int):
        found.append([(f'PB ≤ { clock(projection.target) }', 'good')])

    return found


def averages(result: Result, theme: TerminalTheme) -> list[Parts]:
    """
    Tell the averages an attempt makes.

    Args:
        result: The attempt.
        theme: The theme, which does not have a colour for them all.

    Returns:
        Each average, in a colour of its own if it has one.

    """
    return [
        [(
            f'{ series_label(token) } { clock(value) }',
            token if token in theme else 'average',
        )]
        for token, value in result.averages
    ]


def record_rows(result: Result) -> list[tuple[str, str, list[Parts]]]:
    """
    Tell the records an attempt breaks.

    Args:
        result: The attempt.

    Returns:
        The label of each line, its colour and its value.

    """
    return [
        (
            '' if index else 'Record', 'record',
            [[(f'{ record_name(record.kind)[0] } ', 'text'), *broken(record)]],
        )
        for index, record in enumerate(result.records)
    ]


def draw_rows(
        theme: TerminalTheme,
        rows: Sequence[tuple[str, str, list[Parts]]],
        width: int,
) -> list[Text]:
    """
    Write labels and their values, none of them being folded.

    Args:
        theme: The theme to take the colours from.
        rows: The label of each line, its colour and its values.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    return [
        line for label, name, items in rows
        for line in row(
            theme, label,
            # A value and what it is about stay together
            Text(GAP).join(
                paint(theme, *((hold(text), tone) for text, tone in item))
                for item in items
            ),
            width, name,
        )
    ]


def standing(result: Result) -> tuple[str, str]:
    """
    Tell the one thing to know of an attempt.

    Args:
        result: The attempt.

    Returns:
        A few words, none for an ordinary one, and the name of their colour.

    """
    if result.flag == DNF:
        return DNF, 'bad'
    if result.target is not None:
        return outrun(result.final, result.target)
    if result.flag == PLUS_TWO:
        return PLUS_TWO, 'caution'

    kinds = [record.kind for record in result.records]
    if 'single' in kinds:
        return 'new PB', 'good'
    if kinds:
        return f'best { ", ".join(map(series_label, kinds)) }', 'good'

    return '', 'line'


def draw_result(
        result: Result, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw what an attempt is worth.

    Args:
        result: The attempt.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    first = [duration(result)]
    if result.delta:
        first.append([gap(result.delta)])
    first += averages(result, theme)

    rows = [('Duration', 'duration', first)]
    if result.target is not None:
        rows.append(('Ghost', 'record', [raced(result, result.target)]))
    rows += record_rows(result)
    foot = Text()
    if result.figures:
        if result.figures.measures:
            rows.append((
                'Analysis', 'analysis',
                [[measure] for measure in result.figures.measures],
            ))
        foot = paint(
            theme, linked(theme, result.figures.page, result.figures.url),
            (' ↗', 'dim'),
        )
    rows += [
        (f'Next Ao{ projection.size }', 'estimate', reach(projection))
        for projection in result.projections
    ]

    state, colour = standing(result)

    return frame(
        theme, paint(theme, (result.title, 'bold text')),
        draw_rows(theme, rows, inner(width)),
        width, state=paint(theme, (state, f'bold { colour }')), foot=foot,
        colour=colour, dot='' if state else 'good',
    )


def spell(parts: Parts) -> str:
    """
    Join the parts of a value.

    Args:
        parts: Its parts.

    Returns:
        Their texts.

    """
    return ''.join(text for text, _ in parts)


def result_pairs(result: Result) -> list[tuple[str, str]]:
    """
    Tell what an attempt is worth for a file.

    Args:
        result: The attempt.

    Returns:
        Each label and its value.

    """
    pairs = [('Duration', spell(duration(result)))]
    if result.target is not None:
        pairs.append(('Ghost', spell(raced(result, result.target))))
    if result.delta is not None:
        pairs.append(('Gap', gap(result.delta)[0]))
    pairs += [
        (series_label(token), clock(value))
        for token, value in result.averages
    ]
    pairs += [('Record', spell(broken(record))) for record in result.records]
    if result.figures and result.figures.measures:
        pairs.append((
            'Analysis', ', '.join(text for text, _ in result.figures.measures),
        ))
    pairs += [
        (
            f'Next Ao{ projection.size }',
            ', '.join(map(spell, reach(projection))),
        )
        for projection in result.projections
    ]
    if result.figures:
        pairs.append((result.figures.page, result.figures.url))

    return pairs


def plain_result(result: Result) -> list[str]:
    """
    Write what an attempt is worth for a file.

    Args:
        result: The attempt.

    Returns:
        A line a value.

    """
    return [
        plain_heading(result.title, 'result'),
        *plain_sheet(result_pairs(result)),
    ]


def command_table(
        tokens: Sequence[str], *, cubed: bool, nothing: str = '',
) -> tuple[list[Column], list[list[str]]]:
    """
    Name the commands answering an attempt.

    Args:
        tokens: Commands offered, as keys of `COMMANDS`.
        cubed: Whether a cube is connected, no gesture being told otherwise.
        nothing: What stands for the gesture of a command without any.

    Returns:
        The columns and the rows of the table.

    """
    commands = [COMMANDS[token] for token in tokens]
    columns = [Column('Command'), Column('Keyboard')]
    if not cubed:
        return columns, [
            [command.label, command.keyboard] for command in commands
        ]

    return [*columns, Column('Cube')], [
        [command.label, command.keyboard, command.cube or nothing]
        for command in commands
    ]


def draw_commands(
        title: str, tokens: Sequence[str], theme: TerminalTheme, width: int,
        *, cubed: bool,
) -> list[Text]:
    """
    Draw the help of a decision.

    Args:
        title: What the frame is called.
        tokens: Commands offered, as keys of `COMMANDS`.
        theme: The theme to take the colours from.
        width: Columns available.
        cubed: Whether a cube is connected.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    columns, rows = command_table(tokens, cubed=cubed, nothing=NOTHING)
    colours = ('text', 'bold key', 'bold step')
    body = table(
        theme, columns,
        [
            [
                paint(theme, (cell, 'dim' if cell == NOTHING else colour))
                for cell, colour in zip(line, colours, strict=False)
            ]
            for line in rows
        ],
        inner(width),
    )
    if cubed:
        body.append(paint(theme, (GESTURES, 'comment')))

    return frame(
        theme, paint(theme, (title, 'bold text')), body, width, dot='accent',
    )


def plain_commands(
        title: str, tokens: Sequence[str], *, cubed: bool,
) -> list[str]:
    """
    Write the help of a decision for a file.

    Args:
        title: What the lines are about.
        tokens: Commands offered, as keys of `COMMANDS`.
        cubed: Whether a cube is connected.

    Returns:
        A line a command.

    """
    return [
        plain_heading(title),
        *plain_table(*command_table(tokens, cubed=cubed)),
        *([GESTURES] if cubed else []),
    ]
