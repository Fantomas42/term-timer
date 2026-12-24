"""Screen of the solve just done: how it went, and what to work on."""
from rich.text import Text

from term_timer.interface.design.bricks.frame import compact
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.frame import section
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.detail import DetailView
from term_timer.interface.screens.detail import plain_blocks
from term_timer.interface.screens.findings import draw_diagnostics
from term_timer.interface.screens.findings import draw_highlights
from term_timer.interface.screens.findings import plain_diagnostics
from term_timer.interface.screens.findings import plain_highlights
from term_timer.interface.screens.reconstruction import draw_steps
from term_timer.interface.screens.reconstruction import plain_steps
from term_timer.interface.screens.solve_graphs import draw_graphs
from term_timer.interface.screens.solve_graphs import plain_graphs
from term_timer.solve import Solve


def draw_analysis(
        solve: Solve, view: DetailView, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Draw the solve just done, with the costliest of its diagnostics.

    Args:
        solve: The solve, analysed if it has its moves.
        view: What to show of it, its cube being never shown again.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked, none when nothing is to be shown.

    """
    width = compact(width)
    if solve.method_applied is None:
        return []

    room = inner(width)
    blocks = []
    if view.reconstruction:
        blocks.append(draw_steps(solve, theme, room))
    blocks.append(draw_graphs(solve, view.graphs, theme, room))
    if view.highlights and solve.highlight_texts:
        blocks.append([
            *section(theme, 'Highlights', room),
            *draw_highlights(solve.highlight_texts, theme, room),
        ])
    if view.doctor:
        blocks.append([
            *section(theme, 'Main diagnostic', room),
            *draw_diagnostics(solve.diagnostic_items[:1], theme, room),
        ])
    blocks = [block for block in blocks if block]
    if not blocks:
        return []

    first, *others = blocks

    return frame(
        theme,
        paint(
            theme, ('Analysis', 'bold text'),
            (f' { solve.method_analyser.name }', 'dim'),
        ),
        [*first, *(line for block in others for line in (Text(), *block))],
        width,
    )


def plain_analysis(solve: Solve, view: DetailView) -> list[str]:
    """
    Write the solve just done for a file.

    Args:
        solve: The solve, analysed if it has its moves.
        view: What to show of it.

    Returns:
        The lines, none when nothing is to be shown.

    """
    if solve.method_applied is None:
        return []

    lines = plain_blocks(
        plain_steps(solve) if view.reconstruction else [],
        plain_graphs(solve, view.graphs),
        plain_highlights(solve.highlight_texts) if view.highlights else [],
        plain_diagnostics(solve.diagnostic_items[:1]) if view.doctor else [],
    )
    if not lines:
        return []

    return [plain_heading('analysis', solve.method_analyser.name), *lines]
