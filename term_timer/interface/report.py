"""Lines displayed after a solve."""
from functools import partial
from typing import TYPE_CHECKING

from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.analysis import draw_analysis
from term_timer.interface.screens.analysis import plain_analysis
from term_timer.interface.screens.detail import DetailView
from term_timer.interface.screens.result import Figures
from term_timer.interface.screens.solve_graphs import GraphsView

if TYPE_CHECKING:
    from term_timer.solve import Solve


class SolveReporter:
    """
    Mixin displaying the analysis of a solve.

    What is displayed is chosen by the ``show_*`` attributes, set by the
    class using the mixin.
    """

    if TYPE_CHECKING:
        # Attributes of the classes using the mixin
        free_play: bool
        show_reconstruction: bool
        show_highlights: bool
        show_doctor: bool
        show_time_graph: bool
        show_tps_graph: bool
        show_fluency_graph: bool
        show_recognition_graph: bool

    def analysis_line(self, solve: 'Solve') -> Figures | None:
        """
        Display the analysis of a solve whose moves are known.

        Args:
            solve: The solve, its method and orientation set.

        Returns:
            Its figures, to be read next to its time. A failure only has
            its page.

        """
        page = (
            ('alg.cubing.net', solve.link_alg_cubing) if self.free_play
            else ('Analysis', solve.link_term_timer)
        )
        if not solve.analysable:
            return Figures((), *page)

        view = DetailView(
            reconstruction=self.show_reconstruction,
            graphs=GraphsView(
                time=self.show_time_graph,
                tps=self.show_tps_graph,
                fluency=self.show_fluency_graph,
                recognition=self.show_recognition_graph,
            ),
            highlights=self.show_highlights,
            doctor=self.show_doctor,
        )
        SCREEN.present(
            partial(draw_analysis, solve, view),
            partial(plain_analysis, solve, view),
        )

        return Figures(solve.report_parts, *page)
