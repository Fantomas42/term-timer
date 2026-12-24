"""Lines displayed after a solve."""
from functools import partial
from typing import TYPE_CHECKING

from term_timer.formatter import format_time
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.analysis import draw_analysis
from term_timer.interface.screens.analysis import plain_analysis
from term_timer.interface.screens.detail import DetailView
from term_timer.interface.screens.solve_graphs import GraphsView
from term_timer.stats import TARGET_ALWAYS

if TYPE_CHECKING:
    from rich.console import Console as RichConsole

    from term_timer.solve import Solve


class SolveReporter:
    """
    Mixin displaying the analysis of a solve.

    What is displayed is chosen by the ``show_*`` attributes, set by the
    class using the mixin.
    """

    if TYPE_CHECKING:
        # Attributes from Console mixin
        console: RichConsole

        # Attributes from Scrambler mixin
        counter: int

        # Attributes of the classes using the mixin
        free_play: bool
        show_reconstruction: bool
        show_highlights: bool
        show_doctor: bool
        show_time_graph: bool
        show_tps_graph: bool
        show_fluency_graph: bool
        show_recognition_graph: bool

    def analysis_line(self, solve: 'Solve') -> None:
        """
        Display the analysis of a solve whose moves are known.

        Args:
            solve: The solve, its method and orientation set.

        """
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

        link = (
            solve.link_term_timer
            if not self.free_play
            else solve.link_alg_cubing
        )
        self.console.print(
            f'[localhost][link={ link }]'
            f'Analysis #{ self.counter }:[/link][/localhost] '
            f'{ solve.report_line }',
        )

    def print_projections(
            self, rows: list[tuple[int, int, int, int]],
    ) -> None:
        """
        Display what the next solve can do to the averages.

        Args:
            rows: Size of each average, the range it can reach, and the
                time to beat for a new best.

        """
        width = max(len(f'Ao{ limit }') for limit, *_ in rows)
        for limit, bpa, wpa, target in rows:
            style = f'ao{ limit }' if limit in {5, 12, 100, 1000} else 'result'
            label = f'Ao{ limit }'.ljust(width)
            low = format_time(bpa).strip()
            high = format_time(wpa).strip()
            line = (
                f'[estimate]Estimate #{ self.counter + 1 }:[/estimate] '
                f'[{ style }]{ label }[/{ style }] '
                f'[result]\\[{ low } - { high }][/result]'
            )
            if target == TARGET_ALWAYS:
                line += ' [record]PB any[/record]'
            elif target >= 0:
                line += f' [best]PB ≤ { format_time(target).strip() }[/best]'
            self.console.print(line)
