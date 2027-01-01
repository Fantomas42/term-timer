"""Finding: what a diagnosis blames, what it costs, what to do about it."""
from collections.abc import Iterable
from typing import Final
from typing import Literal

from rich.text import Text

from term_timer.interface.design.bricks.text import Content
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import as_text
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.bricks.text import spread
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.theme import TerminalTheme

Severity = Literal['critical', 'high', 'medium', 'low']

# The squares tell the severity without the colour
SQUARES: Final[dict[Severity, str]] = {
    'critical': '■■■■',
    'high': '■■■□',
    'medium': '■■□□',
    'low': '■□□□',
}

# Columns of a severity, the longest one and its squares
SEVERITY_WIDTH: Final = 13

# Columns a rule needs to be seen as one
SHORTEST_RULE: Final = 2


def written(theme: TerminalTheme, content: Content, name: str) -> Text:
    """
    Colour a sentence, unless it already has its colours.

    Returns:
        The text.

    """
    return paint(
        theme, (content, name) if isinstance(content, str) else content,
    )


def severity_tag(theme: TerminalTheme, severity: Severity) -> Text:
    """
    Tell a severity, in a cell of its own.

    Args:
        theme: The theme to take the colours from.
        severity: The severity.

    Returns:
        A text always as wide, so that what follows is aligned.

    """
    return align(
        paint(theme, (f'{ SQUARES[severity] } { severity }', severity)),
        SEVERITY_WIDTH,
    )


def finding(  # ruff: ignore[too-many-parameters, too-many-positional-parameters]
        theme: TerminalTheme,
        severity: Severity,
        content: Content,
        cost: str,
        advice: Iterable[Content],
        width: int,
) -> list[Text]:
    """
    Write a finding, its cost on the right, the advice under it.

    Args:
        theme: The theme to take the colours from.
        severity: How bad it is.
        content: What was found.
        cost: The time it costs.
        advice: What to do, one sentence a line.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    head = Text.assemble(
        severity_tag(theme, severity), ' ',
        written(theme, content, 'bold text'),
    )

    return [
        *spread(head, paint(theme, (cost, 'text')), width, 2),
        *(
            Text.assemble('  ', line)
            for sentence in advice
            for line in wrap(written(theme, sentence, 'dim'), width - 2)
        ),
    ]


def finding_place(
        theme: TerminalTheme,
        place: str,
        cost: str,
        width: int,
        command: str = '',
) -> list[Text]:
    """
    Open the findings of a step, with what to run to work on it.

    Args:
        theme: The theme to take the colours from.
        place: The step, or the whole solve.
        cost: The time its costliest finding costs.
        width: Columns available.
        command: The command to run, under the rule when it is too long.

    Returns:
        The lines, none wider than asked.

    """
    *above, head = wrap(
        paint(theme, (place, 'bold examen'), ' ', (cost, 'bold text')), width,
    )
    run = as_text(paint(theme, ('→ ', 'accent'), (command, 'link')))
    room = width - head.cell_len - 1
    beside = (
        command and '\n' not in command
        and room - run.cell_len - 1 >= SHORTEST_RULE
    )
    if beside:
        room -= run.cell_len + 1

    line = paint(theme, head, ' ', ('─' * room, 'faint')) if room > 0 else head
    if beside:
        return [*above, Text.assemble(line, ' ', run)]

    return [
        *above, line,
        *(wrap(Text.assemble('  ', run), width, 4) if command else ()),
    ]
