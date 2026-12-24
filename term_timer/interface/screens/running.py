"""An attempt being timed: its inspection, its steps, its running time."""
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.constants import SECOND
from term_timer.formatter import format_duration
from term_timer.formatter import format_time
from term_timer.interface.design.bricks.bar import FULL
from term_timer.interface.design.bricks.bar import bar
from term_timer.interface.design.bricks.frame import compact
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.frame import living_frame
from term_timer.interface.design.bricks.gap import gap
from term_timer.interface.design.bricks.row import row
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.race import draw_gaps
from term_timer.interface.screens.race import draw_lead
from term_timer.interface.screens.race import draw_target
from term_timer.interface.screens.race import margin
from term_timer.interface.screens.race import outrun
from term_timer.interface.screens.race import spell_target
from term_timer.interface.screens.reconstruction import step_colours

# Seconds left under which the inspection gets urgent, then critical
INSPECTION_CAUTION: Final = 3
INSPECTION_WARNING: Final = 1

THRESHOLDS: Final = (
    f'caution under { INSPECTION_CAUTION }s,'
    f' warning under { INSPECTION_WARNING }s'
)

GAP: Final = '  '

# Columns of the bar of the steps: under the first, it tells nothing
SHORTEST_BAR: Final = 8
LONGEST_BAR: Final = 40


class Step(NamedTuple):
    """
    A step done, its times in nanoseconds.

    Attributes:
        name: What it is called.
        time: When it was done, from the start.
        delta: Time it took.
        htm: Its moves.
        ghost: When the ghost had done as many, None without one.

    """

    name: str
    time: int
    delta: int
    htm: int
    ghost: int | None = None

    @property
    def gap(self) -> int | None:
        """Time lost on the ghost, under zero when ahead of it."""
        return None if self.ghost is None else self.time - self.ghost


class Running(NamedTuple):
    """
    An attempt being timed, or just stopped.

    Attributes:
        title: What the attempt is called.
        motto: Words before the running time, as the user wants them.
        colour: Name of the colour of that time.
        clock: The running time, as it is written.
        steps: Steps done, in their order.
        names: Columns of the longest name, for the others not to move.
        target: The time to beat, None when nothing is raced.
        total: Time it was stopped at, None while it runs, 0 for an
            attempt given up.

    """

    title: str
    motto: str
    colour: str
    clock: str
    steps: tuple[Step, ...] = ()
    names: int = 0
    target: int | None = None
    total: int | None = None


def inspection_colour(remaining: float) -> str:
    """
    Tell how urgent it is to start.

    Args:
        remaining: Seconds left.

    Returns:
        A name of the theme.

    """
    if remaining < INSPECTION_WARNING:
        return 'bad'
    if remaining < INSPECTION_CAUTION:
        return 'caution'

    return 'accent'


def draw_inspection(
        remaining: float,
        length: float,
        clock: str,
        theme: TerminalTheme,
        width: int,
) -> list[Text]:
    """
    Draw the countdown.

    Args:
        remaining: Seconds left.
        length: Seconds it lasts.
        clock: What is left, as it is written.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    room = inner(width)
    colour = inspection_colour(remaining)

    return living_frame(
        theme, paint(theme, ('Inspection', 'bold text')),
        [
            *row(
                theme, 'Inspection', paint(theme, (clock, f'bold { colour }')),
                room, 'inspection',
            ),
            bar(theme, remaining / length if length else 0, room, colour),
        ],
        width, colour=colour,
        state=paint(theme, (THRESHOLDS, 'dim')),
    )


def step_lines(
        theme: TerminalTheme, view: Running, width: int,
) -> list[Text]:
    """
    Draw the steps done, a line each.

    Their bars share a scale: the time up to the last step done, or in a
    race the largest gap with the ghost.

    Args:
        theme: The theme to take the colours from.
        view: The attempt.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    steps = view.steps
    colours = step_colours([step.name for step in steps])
    gaps = [step.gap for step in steps]
    raced = any(delta is not None for delta in gaps)

    columns: list[tuple[bool, list[Content]]] = [
        (False, [
            paint(theme, (step.name.ljust(view.names), colour))
            for step, colour in zip(steps, colours, strict=True)
        ]),
        (True, [
            paint(theme, (format_time(step.time), 'text')) for step in steps
        ]),
        (True, [
            paint(theme, (f'+{ format_duration(step.delta) }', 'dim'))
            if index else '' for index, step in enumerate(steps)
        ]),
        (True, [paint(theme, (f'{ step.htm } HTM', 'htm')) for step in steps]),
    ]
    if raced:
        columns += [
            (True, [
                '' if step.ghost is None else paint(
                    theme, ('ghost ', 'dim'),
                    (format_duration(step.ghost), 'text'),
                )
                for step in steps
            ]),
            (True, [
                '' if delta is None else gap(theme, delta) for delta in gaps
            ]),
        ]

    cells = []
    for right, column in columns:
        texts = [Text.assemble(cell) for cell in column]
        size = max(text.cell_len for text in texts)
        cells.append([align(text, size, right=right) for text in texts])

    lines = [Text(GAP).join(line) for line in zip(*cells, strict=True)]
    room = min(LONGEST_BAR, width - lines[0].cell_len - len(GAP))
    if raced:
        # None of them when there is no room
        for line, drawn in zip(
                lines, draw_gaps(theme, gaps, room), strict=False,
        ):
            line.append(GAP).append_text(drawn)
    elif room >= SHORTEST_BAR:
        for line, step, colour in zip(lines, steps, colours, strict=True):
            line.append_text(paint(
                theme, GAP, *step_part(step, steps[-1].time, room, colour),
            ))

    return [
        piece for line in lines
        for piece in wrap(line, width, len(GAP))
    ]


def step_part(
        step: Step, total: int, width: int, colour: str,
) -> tuple[str, tuple[str, str]]:
    """
    Place a step in the time spent so far.

    Args:
        step: The step.
        total: Time of the whole bar.
        width: Its columns.
        colour: Name of the colour of the step.

    Returns:
        The blank before it, and its part: one column at least.

    """
    scale = width / total if total else 0
    start = min(round((step.time - step.delta) * scale), width - 1)
    end = max(round(step.time * scale), start + 1)

    return ' ' * start, (FULL * (end - start), colour)


def outcome(view: Running) -> tuple[str, str]:
    """
    Tell how an attempt ended.

    It is solved when its last step is what stopped the time. Then only
    does it win or lose, against the time to beat: the last one of the
    steps of the ghost leaves its penalty out.

    Args:
        view: The attempt, stopped.

    Returns:
        A word and the name of its colour.

    """
    if not view.total:
        return 'given up', 'caution'

    last = view.steps[-1] if view.steps else None
    if last is None or last.time != view.total:
        return 'stopped', 'caution'
    if view.target is None:
        return 'solved', 'good'

    return outrun(view.total, view.target)


def draw_running(
        view: Running, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw an attempt: its steps, and its time under them while it runs.

    Args:
        view: The attempt.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    width = compact(width)
    title = paint(theme, (view.title, 'bold text'))
    body = step_lines(theme, view, inner(width)) if view.steps else []

    if view.total is not None:
        word, colour = outcome(view)
        if view.target is None or word not in {'WIN', 'LOSS'}:
            return frame(
                theme, title, body, width, dot=colour,
                state=paint(theme, (word, 'dim')),
            )
        return frame(
            theme, title, body, width, colour=colour,
            state=paint(
                theme, (word, f'bold { colour }'),
                (hold(f' { margin(view.total, view.target) }'), 'text'),
            ),
        )

    clock = paint(theme, (hold(view.clock), 'bold text'))
    if view.motto:
        clock = paint(theme, (view.motto, f'bold { view.colour }'), ' ', clock)
    if view.steps and (delta := view.steps[-1].gap) is not None:
        clock = paint(theme, clock, GAP, draw_lead(theme, delta))

    return living_frame(
        theme, title, [*body, clock], width,
        state=draw_target(theme, view.target, 'solving', 'accent'),
    )


def plain_running(view: Running) -> list[str]:
    """
    Write the steps of an attempt that is over for a file.

    Args:
        view: The attempt.

    Returns:
        A line a step.

    """
    columns = [
        Column('Step'), Column('Time', right=True), Column('Delta', right=True),
        Column('HTM', right=True),
    ]
    rows = [
        [
            step.name, format_time(step.time),
            f'+{ format_duration(step.delta) }' if index else '',
            str(step.htm),
        ]
        for index, step in enumerate(view.steps)
    ]
    if any(step.ghost is not None for step in view.steps):
        columns += [Column('Ghost', right=True), Column('Gap', right=True)]
        for line, step in zip(rows, view.steps, strict=True):
            line.extend(
                ['', ''] if step.ghost is None else [
                    format_duration(step.ghost),
                    f'{ (step.time - step.ghost) / SECOND:+.2f}',
                ],
            )

    word = outcome(view)[0]
    notes = [word]
    if view.target is not None:
        if view.total and word in {'WIN', 'LOSS'}:
            notes = [f'{ word } { margin(view.total, view.target) }']
        notes.append(spell_target(view.target))

    return [
        plain_heading(view.title, *notes),
        *plain_table(columns, rows),
    ]
