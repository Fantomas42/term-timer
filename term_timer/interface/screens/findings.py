"""Screen of what a solve did well, and of what to work on."""
import re
from collections.abc import Sequence
from typing import Final
from typing import cast

from rich.text import Text

from term_timer.doctor import Diagnostic
from term_timer.doctor import group_solve_diagnostics
from term_timer.interface.design.bricks.finding import Severity
from term_timer.interface.design.bricks.finding import finding
from term_timer.interface.design.bricks.finding import finding_place
from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.plain import plain_sheet
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme

NO_ISSUE: Final = 'No issue detected, sane solve!'

SENTENCE_END: Final = re.compile(r'(?<=\.) +')


def place_name(location: str) -> str:
    """
    Name where something was found.

    Returns:
        The step, or that it is the whole solve.

    """
    return 'Global' if location == 'global' else location


def draw_highlights(
        texts: Sequence[str], theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw what went well.

    Args:
        texts: One sentence a success.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    return [
        line for text in texts
        for line in wrap(
            paint(theme, ('✦ ', 'good'), (text, 'highlight')), width, 2,
        )
    ]


def draw_diagnostics(
        items: Sequence[Diagnostic], theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw what to work on, the places costing the most first.

    Args:
        items: The diagnostics.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked, a sentence without a diagnostic.

    """
    if not items:
        return message(theme, 'good', paint(theme, (NO_ISSUE, 'text')), width)

    lines: list[Text] = []
    for group in group_solve_diagnostics(list(items)):
        if lines:
            lines.append(Text())
        lines.extend(finding_place(
            theme, place_name(group['location']),
            f'{ group["impact_seconds"]:.2f}s', width, group['command'],
        ))
        for item in group['diagnostics']:
            lines.extend(finding(
                theme, cast('Severity', str(item['severity'])),
                item['description'],
                f'{ item["impact_seconds"]:.2f}s',
                SENTENCE_END.split(item['recommendation']), width,
            ))

    return lines


def plain_highlights(texts: Sequence[str]) -> list[str]:
    """
    Write what went well for a file.

    Args:
        texts: One sentence a success.

    Returns:
        A line a success.

    """
    return plain_sheet([('Highlight', text) for text in texts])


def plain_diagnostics(items: Sequence[Diagnostic]) -> list[str]:
    """
    Write what to work on for a file.

    Args:
        items: The diagnostics.

    Returns:
        A line a diagnostic, in the order of the screen.

    """
    if not items:
        return [NO_ISSUE]

    return plain_table(
        [
            Column('Place'), Column('Severity'), Column('Cost', right=True),
            Column('Finding'), Column('Command'), Column('Advice'),
        ],
        [
            [
                place_name(group['location']), item['severity'],
                f'{ item["impact_seconds"]:.2f}s', item['description'],
                item['command'], item['recommendation'],
            ]
            for group in group_solve_diagnostics(list(items))
            for item in group['diagnostics']
        ],
    )
