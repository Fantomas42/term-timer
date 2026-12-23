"""Detail panel for displaying solve information."""
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import RichLog
from textual.widgets import Static

from term_timer.config import CUBE_METHOD
from term_timer.config import DISPLAY_CONFIG
from term_timer.interface.design.bricks.text import STANDARD_WIDTH
from term_timer.interface.design.theme import current_theme
from term_timer.interface.screens.detail import DetailView
from term_timer.interface.screens.detail import draw_detail
from term_timer.interface.screens.solve_graphs import GraphsView
from term_timer.solve import Solve


def shown_view() -> DetailView:
    """
    Read what the configuration shows of a solve.

    Returns:
        The same choices as those of the commands.

    """
    def shown(name: str) -> bool:
        return bool(DISPLAY_CONFIG.get(name, True))

    return DetailView(
        cube=shown('scramble'),
        reconstruction=shown('reconstruction'),
        graphs=GraphsView(
            time=shown('time_graph'),
            tps=shown('tps_graph'),
            fluency=shown('fluency_graph'),
            recognition=shown('recognition_graph'),
        ),
        highlights=shown('highlights'),
        doctor=shown('doctor'),
    )


class DetailPanel(VerticalScroll):
    """Panel displaying detailed solve information."""

    DEFAULT_CSS = """
    DetailPanel {
        width: 1fr;
        border-top: solid $primary;
    }

    DetailPanel > Static {
        background: $boost;
        padding: 1;
        text-style: bold;
    }

    DetailPanel RichLog {
        height: 1fr;
        padding: 0 1;
    }
    """

    def __init__(self) -> None:
        """Initialize the detail panel."""
        super().__init__()
        self.current_solve: Solve | None = None

    @staticmethod
    def compose() -> ComposeResult:
        """
        Compose the detail panel.

        Yields:
            Widget components for the detail panel layout.

        """
        yield Static('Solve Detail')
        yield RichLog(
            highlight=True, markup=True, wrap=True, auto_scroll=False,
        )

    def display_solve(
        self,
        solve: Solve,
        solve_index: int,
        cube_size: int,
    ) -> None:
        """
        Display detailed information for a solve.

        The screen is the one of the ``detail`` command, so that the
        browser and the CLI stay consistent.

        Args:
            solve: Solve object to display.
            solve_index: 1-based index of the solve within the stack.
            cube_size: Cube dimension (e.g., 3 for 3x3x3).

        """
        self.current_solve = solve

        header = self.query_one(Static)
        header.update(
            f'Solve Detail: { cube_size }x{ cube_size }x{ cube_size } '
            f'#{ solve_index }',
        )

        log = self.query_one(RichLog)
        log.clear()

        # Its scroll bar takes some of the columns of the log
        width = log.scrollable_content_region.width or STANDARD_WIDTH
        for line in self.render_detail(solve, width):
            log.write(line, width=width)

        # Keep the panel pinned to the top when switching solves rather
        # than following the freshly written content to the bottom.
        log.scroll_home(animate=False)
        self.scroll_home(animate=False)

    @staticmethod
    def render_detail(solve: Solve, width: int) -> list[Text]:
        """
        Draw the solve as the detail command does.

        Args:
            solve: The solve, analysed here.
            width: Columns of the panel.

        Returns:
            The lines, none wider than the panel.

        """
        solve.method_name = CUBE_METHOD
        solve.orientation = 'auto'
        solve.disable_rotations = False

        return draw_detail(solve, shown_view(), current_theme(), width)
