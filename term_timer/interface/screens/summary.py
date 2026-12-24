"""A solve in a few words, before it is changed."""
from rich.text import Text

from term_timer.constants import DNF
from term_timer.formatter import format_time
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.text import flow
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import linked
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import GAP
from term_timer.interface.design.plain import plain
from term_timer.interface.design.theme import TerminalTheme
from term_timer.solve import Solve

# Columns of the light, under which the figures of the moves are aligned
LIGHT = 2


def facts(solve: Solve) -> list[tuple[str, str]]:
    """
    Tell what a solve is worth, and when it was done.

    Args:
        solve: The solve.

    Returns:
        The facts, with the name of their style.

    """
    day = solve.datetime.astimezone().strftime('%Y-%m-%d %H:%M')
    told = [
        (format_time(solve.time).strip(), 'bold time'), (day, 'date'),
    ]
    if solve.flag:
        told.append((
            solve.flag, 'bold dnf' if solve.flag == DNF else 'bold plus-two',
        ))

    return told


def draw_summary(
        title: str, solve: Solve, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw a solve, the figures of its moves under it.

    Args:
        title: What the solve is called, a link to its page.
        solve: The solve.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    dot = paint(theme, (' · ', 'dim'))
    lines = message(theme, 'none', dot.join([
        linked(theme, title, solve.link_term_timer),
        *(paint(theme, (hold(text), name)) for text, name in facts(solve)),
    ]), width)
    figures = flow(
        (paint(theme, (hold(text), name)) for text, name in solve.report_parts),
        width - LIGHT,
    )

    return [*lines, *(Text.assemble(' ' * LIGHT, line) for line in figures)]


def plain_summary(title: str, solve: Solve) -> list[str]:
    """
    Write a solve for a file.

    Args:
        title: What the solve is called.
        solve: The solve.

    Returns:
        The solve on a line, then the figures of its moves if there are.

    """
    lines = [GAP.join((title, *(plain(text) for text, _ in facts(solve))))]
    if solve.report_parts:
        lines.append(', '.join(text for text, _ in solve.report_parts))

    return lines
