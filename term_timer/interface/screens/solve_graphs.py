"""Graphs of a solve: its moves over time, then a level for each step."""
from collections.abc import Sequence
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.constants import SECOND
from term_timer.interface.design.bricks.curve import Series
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.solve_graph import Stretch
from term_timer.interface.design.bricks.solve_graph import solve_graph
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.reconstruction import StepRow
from term_timer.interface.screens.reconstruction import step_rows
from term_timer.solve import Solve

# Kinds of the steps that were turned: the others are skipped, or gather
# those that follow
TURNED: Final = frozenset({'step', 'substep'})

# Values a step is spread over, so that its level is flat
SPREAD: Final = 48


class GraphsView(NamedTuple):
    """Which graphs to show of a solve."""

    time: bool = True
    tps: bool = True
    fluency: bool = True
    recognition: bool = True


class Move(NamedTuple):
    """A move of a solve, and when it was turned."""

    step: str
    colour: str
    text: str
    # In milliseconds, from the first move
    time: float


def turned_rows(solve: Solve) -> list[StepRow]:
    """
    Read the steps of a solve that have moves.

    Returns:
        Their rows, in their order.

    """
    return [row for row in step_rows(solve) if row.kind in TURNED]


def timed_moves(solve: Solve, rows: Sequence[StepRow]) -> list[Move]:
    """
    Read when each move of a solve was turned.

    Args:
        solve: The solve, analysed here or by the daemon.
        rows: Its steps that have moves.

    Returns:
        The moves as they were turned, the cube held as in the solve.

    """
    if solve.method_applied is None:
        return []

    steps = [
        step for step in solve.method_applied.summary
        if step['type'] in TURNED
    ]

    return [
        Move(row.name, row.colour, str(move.untimed), time)
        for row, step in zip(rows, steps, strict=True)
        for move, time in zip(
            step['moves_reoriented'], step['times'], strict=True,
        )
    ]


def draw_times(
        solve: Solve, rows: Sequence[StepRow],
        theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw when each move was turned, a step ending where the next starts.

    Returns:
        The lines, none wider than asked.

    """
    moves = timed_moves(solve, rows)
    steps = []
    for row in rows:
        times = [move.time for move in moves if move.step == row.name]
        steps.append(Stretch(
            f'{ row.name } { times[-1] / 1000:.2f}', row.colour, len(times),
        ))

    return solve_graph(
        theme, 'Time of each move',
        [Series('Time', 'accent', [move.time / 1000 for move in moves])],
        width, unit='s', steps=steps,
    )


def draw_levels(  # ruff: ignore[too-many-parameters]
        rows: Sequence[StepRow],
        title: str,
        levels: Sequence[tuple[str, str, Sequence[float | None]]],
        theme: TerminalTheme,
        width: int,
        *,
        unit: str,
        digits: int = 1,
        whole: float | None = None,
) -> list[Text]:
    """
    Draw a level for each step, all as wide: the shortest one is read too.

    Args:
        rows: The steps.
        title: What is drawn.
        levels: Name, colour and levels of each series.
        theme: The theme to take the colours from.
        width: Columns available.
        unit: Unit of the levels.
        digits: Decimals of the scale.
        whole: The level of the whole solve, None for none.

    Returns:
        The lines, none wider than asked, nothing without a level.

    """
    return solve_graph(
        theme, title,
        [
            Series(
                name, colour,
                [value for value in values for _ in range(SPREAD)],
                extent=True,
            )
            for name, colour, values in levels
        ],
        width, unit=unit, digits=digits, whole=whole,
        steps=[Stretch(row.name, row.colour, 1) for row in rows],
    )


def draw_fluency(
        solve: Solve, rows: Sequence[StepRow],
        theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the fluency of each step, a step of two moves having none.

    Returns:
        The lines, a sentence when no step has any.

    """
    return draw_levels(
        rows, 'Fluency',
        [('Fluency', 'accent', [row.fluency or None for row in rows])],
        theme, width, unit='%', digits=0, whole=solve.fluency or None,
    ) or message(theme, 'none', paint(
        theme, ('Too few moves to measure a fluency.', 'dim'),
    ), width)


def draw_graphs(
        solve: Solve, view: GraphsView, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the graphs of a solve, one under the other.

    Args:
        solve: The solve, analysed if it has its moves.
        view: Which ones.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked, nothing without its moves.

    """
    if not any(view) or solve.method_applied is None:
        return []

    rows = turned_rows(solve)
    blocks = []
    if view.time:
        blocks.append(draw_times(solve, rows, theme, width))
    if view.tps:
        blocks.append(draw_levels(
            rows, 'Turns per second',
            [
                ('Without the recognition', 'tps-e',
                 [row.execution_tps for row in rows]),
                ('TPS', 'tps', [row.tps for row in rows]),
            ],
            theme, width, unit='TPS', whole=solve.tps,
        ))
    if view.fluency:
        blocks.append(draw_fluency(solve, rows, theme, width))
    if view.recognition:
        # One over the other: the lowest is known without its colour
        blocks.append(draw_levels(
            rows, 'Recognition and execution',
            [
                ('Recognition + execution', 'accent',
                 [row.time / SECOND for row in rows]),
                ('Recognition', 'caution',
                 [row.recognition / SECOND for row in rows]),
            ],
            theme, width, unit='s',
        ))
    first, *others = blocks

    return [*first, *(line for block in others for line in (Text(), *block))]


def plain_graphs(solve: Solve, view: GraphsView) -> list[str]:
    """
    Write what the graphs of a solve are made of, for a file.

    Args:
        solve: The solve, analysed if it has its moves.
        view: Which graphs.

    Returns:
        A line a move, then a line a step, nothing without its moves.

    """
    if not any(view) or solve.method_applied is None:
        return []

    rows = turned_rows(solve)
    lines = []
    if view.time:
        lines = plain_table(
            [Column('Number', right=True), Column('Move'),
             Column('Elapsed', right=True), Column('Step')],
            [
                [str(number), move.text, f'{ move.time / 1000:.3f}', move.step]
                for number, move in enumerate(
                    timed_moves(solve, rows), start=1,
                )
            ],
        )

    columns: list[tuple[str, list[str]]] = []
    if view.tps:
        columns += [
            ('TPS', [f'{ row.tps:.2f}' for row in rows]),
            ('eTPS', [f'{ row.execution_tps:.2f}' for row in rows]),
        ]
    if view.fluency:
        columns.append(('Fluency', [
            f'{ row.fluency }%' if row.fluency else '' for row in rows
        ]))
    if view.recognition:
        columns += [
            ('Reco', [f'{ row.recognition / SECOND:.2f}' for row in rows]),
            ('Exec', [f'{ row.execution / SECOND:.2f}' for row in rows]),
        ]
    if columns:
        lines += [''] if lines else []
        lines += plain_table(
            [
                Column('Step'),
                *(Column(title, right=True) for title, _ in columns),
            ],
            list(zip(
                [row.name for row in rows],
                *(cells for _, cells in columns), strict=True,
            )),
        )

    return lines
