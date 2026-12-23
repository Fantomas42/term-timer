"""
Statistics in the terminal.

Everything here draws and nothing computes: the figures come from
``term_timer.stats``, of this process or of the daemon.
"""
from bisect import bisect_right
from datetime import date
from functools import partial
from typing import TYPE_CHECKING

import plotext as plt
from cubing_algs.annotations import CubeOrientation
from cubing_algs.cases.case import Case
from rich import box
from rich.table import Table

from term_timer.config import STATS_GRAPH_SERIES
from term_timer.constants import DAILY_DIRECTORY
from term_timer.constants import DAILY_DNF_SQUARE
from term_timer.constants import DAILY_ZONE_EDGES
from term_timer.constants import DAILY_ZONE_SQUARES
from term_timer.constants import DNF
from term_timer.constants import GRAPH_CONSOLE_LIMIT
from term_timer.constants import SECOND
from term_timer.formatter import format_duration
from term_timer.formatter import format_fluency
from term_timer.formatter import format_fsrs_due
from term_timer.formatter import format_fsrs_state
from term_timer.formatter import format_term_timer_case_url
from term_timer.formatter import format_time
from term_timer.interface.console import console
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.attempts import Attempt
from term_timer.interface.screens.attempts import AttemptsView
from term_timer.interface.screens.attempts import draw_attempts
from term_timer.interface.screens.attempts import plain_attempts
from term_timer.interface.screens.detail import DetailView
from term_timer.interface.screens.detail import draw_detail
from term_timer.interface.screens.detail import plain_detail
from term_timer.interface.screens.notice import notice
from term_timer.interface.screens.notice import parting
from term_timer.interface.screens.solve_graphs import GraphsView
from term_timer.interface.screens.stats import draw_stats
from term_timer.interface.screens.stats import plain_stats
from term_timer.interface.screens.trend import draw_trend
from term_timer.interface.screens.trend import has_trend
from term_timer.interface.screens.trend import plain_trend
from term_timer.solve import Solve
from term_timer.stats import DailySummary
from term_timer.stats import DrillStatistics
from term_timer.stats import SolveStatistics
from term_timer.stats import Statistics

if TYPE_CHECKING:
    from term_timer.fsrs.storage import CaseTraining


class StatisticsPrinter:
    """
    Draws the reports of ``term_timer.stats``.

    A report may come from the daemon: nothing here needs the solves it
    was made of.
    """

    @staticmethod
    def detail(  # ruff: ignore[too-many-parameters]
            solve: Solve,
            *,
            show_highlights: bool,
            show_doctor: bool,
            show_cube: bool,
            show_reconstruction: bool,
            show_tps_graph: bool,
            show_time_graph: bool,
            show_fluency_graph: bool,
            show_recognition_graph: bool,
    ) -> None:
        """
        Display detailed analysis for a specific solve.

        Shows comprehensive metrics including timing, method analysis,
        recognition/execution breakdown, and optional visualizations.

        Args:
            solve: The solve, analysed here or by the daemon.
            show_highlights: Whether to display highlights after analyse.
            show_doctor: Whether to display doctor diagnostics after analyse.
            show_cube: Whether to display scrambled cube state.
            show_reconstruction: Whether to show move sequence breakdown.
            show_tps_graph: Whether to display turns per second graph.
            show_time_graph: Whether to display timing breakdown graph.
            show_fluency_graph: Whether to display fluency graph.
            show_recognition_graph: Whether to display recognition timing
                graph.

        """
        view = DetailView(
            cube=show_cube,
            reconstruction=show_reconstruction,
            graphs=GraphsView(
                time=show_time_graph,
                tps=show_tps_graph,
                fluency=show_fluency_graph,
                recognition=show_recognition_graph,
            ),
            highlights=show_highlights,
            doctor=show_doctor,
        )
        SCREEN.present(
            partial(draw_detail, solve, view),
            partial(plain_detail, solve, view),
        )


class SolveStatisticsReporter(SolveStatistics):
    """Statistics of solves at hand, computed and drawn at once."""

    def print_summary(
            self, title: str = 'Statistics', note: str = '',
            command: str = '', noun: str = 'solve',
    ) -> None:
        """
        Compute and display the summary of the solves.

        Args:
            title: What the figures are about.
            note: Where the solves come from.
            command: What they are about in a file, the title by default.
            noun: What one of the solves is called.

        """
        report = self.summary_report()
        SCREEN.present(
            partial(
                draw_stats, report, title, note, self.stack_time, noun=noun,
            ),
            partial(plain_stats, command or title.lower(), report, note),
        )

    def graph(self, title: str = 'Tendencies', noun: str = 'solve') -> None:
        """
        Compute and display the trends of the solves.

        Nothing is said below two solves with a time: this one goes with
        other figures.

        Args:
            title: Title of the graph.
            noun: What one of the solves is called.

        """
        report = self.graph_report(STATS_GRAPH_SERIES[:GRAPH_CONSOLE_LIMIT])
        if has_trend(report):
            SCREEN.present(*parting())
            SCREEN.present(
                partial(draw_trend, report, title, '', noun=noun),
                partial(plain_trend, title.lower(), report, ''),
            )

    def detail(
            self,
            solve_id: int,
            method: str,
            orientation: CubeOrientation,
            *,
            disable_rotations: bool,
            **shown: bool,
    ) -> None:
        """
        Analyse and display one of the solves.

        Args:
            solve_id: 1-based index of the solve to analyze.
            method: Solving method name for analysis (e.g., 'CFOP').
            orientation: Cube orientation string (e.g., 'UF').
            disable_rotations: Disable rotations for analysis.
            shown: What is displayed, see ``StatisticsPrinter.detail``.

        """
        try:
            solve = self.stack[solve_id - 1]
        except IndexError:
            SCREEN.present(*notice('bad', f'Invalid solve #{ solve_id }'))
            return

        solve.method_name = method
        solve.orientation = orientation
        solve.disable_rotations = disable_rotations

        StatisticsPrinter.detail(solve, **shown)

    def attempts_listing(self, command: str = '') -> None:
        """
        List the attempts recorded on a fixed scramble, oldest first.

        The index is the position of the attempt in the file, the very one
        ``--detail`` takes as argument.

        Args:
            command: What shows the attempts, empty when nothing can read
                them again.

        """
        view = AttemptsView(
            self.cube_size,
            [
                Attempt(
                    rank, solve.final_time, solve.date, solve.flag,
                    # The web has no page for the attempts of a ghost
                    solve.link_term_timer
                    if solve.directory == DAILY_DIRECTORY else '',
                )
                for rank, solve in enumerate(self.stack, 1)
            ],
            command,
        )
        SCREEN.present(*parting())
        SCREEN.present(
            partial(draw_attempts, view), partial(plain_attempts, view),
        )


class DailySummaryReporter(DailySummary):
    """The participation summary, able to write a day to its share card."""

    @staticmethod
    def zone_index(time: int) -> int | None:
        """
        Place a time in the fixed zones of the daily.

        Returns:
            Index in DAILY_ZONE_SQUARES, 0 being the fastest zone, None
            for a DNF.

        """
        if not time:
            return None

        return bisect_right(DAILY_ZONE_EDGES, time / SECOND)

    def square(self, time: int) -> str:
        """
        Draw the square of an attempt on the share card.

        Returns:
            The square of the zone of the time, a dark one for a DNF.

        """
        index = self.zone_index(time)
        if index is None:
            return DAILY_DNF_SQUARE

        return DAILY_ZONE_SQUARES[index]

    def squares(self, day: date) -> str:
        """
        Draw one square per attempt of a day, in attempt order.

        Returns:
            The squares of the day, empty without session.

        """
        return ''.join(
            self.square(time)
            for time in self.sessions.get(day, [])
        )

    def share_card(self, day: date) -> str:
        """
        Write the share card of a day, the way a Wordle result is shared.

        Returns:
            A title line with the number, the day and its best time, and
            a line of squares, one per attempt.

        """
        number = self.day_number(day)
        title = 'Term Timer Daily'
        if number:
            title += f' #{ number }'

        best = self.days[day].best if day in self.days else 0
        time = f'{ best / SECOND:.2f}' if best else DNF

        return f'{ title } · { day } · { time }\n{ self.squares(day) }'


class DrillStatisticsReporter(DrillStatistics):
    """Displays the statistics of a drill session."""

    def time_graph(self) -> None:
        """Display a terminal line graph of rep times."""
        plt.clear_figure()
        times = [t / SECOND for t in self.stack_time]
        plt.plot(times, marker='braille', label='Time', color=45)
        plt.hline(self.mean / SECOND, 'red')
        plt.xticks(list(range(1, len(times) + 1)))
        plt.title('Rep Times (seconds)')
        plt.plot_size(height=15)
        plt.canvas_color('default')
        plt.axes_color('default')
        plt.ticks_color((0, 175, 255))
        plt.ticks_style('bold')
        plt.show()

    def tps_graph(self) -> None:
        """Display a terminal line graph of TPS per rep."""
        plt.clear_figure()
        plt.plot(self.rep_tps, marker='braille', label='TPS', color=119)
        plt.hline(self.mean_tps, 'red')
        plt.xticks(list(range(1, len(self.rep_tps) + 1)))
        plt.title('Turns Per Second')
        plt.plot_size(height=15)
        plt.canvas_color('default')
        plt.axes_color('default')
        plt.ticks_color((0, 175, 255))
        plt.ticks_style('bold')
        plt.show()

    def print_summary(self) -> None:
        """Display drill session statistics summary."""
        has_fluency = bool(self.mean_fluency)

        console.print('[title]Drill summary[/title]')
        console.print(
            '[stats]Reps  :[/stats]',
            f'[result]{ self.total }[/result]',
        )
        if self.total_moves:
            console.print(
                '[stats]Moves :[/stats]',
                f'[result]{ self.total_moves }[/result]',
            )
        console.print(
            '[stats]Time  :[/stats]',
            f'[result]{ format_time(self.total_time) }[/result]',
        )
        console.print(
            '[stats]Mean  :[/stats]',
            f'[result]{ format_time(self.mean) }[/result]',
            f'[tps]{ self.mean_tps:05.2f} TPS[/tps]',
            f'{ format_fluency(self.mean_fluency) if has_fluency else "" }',
        )
        console.print(
            '[stats]Best  :[/stats]',
            f'[green]{ format_time(self.best) }[/green]',
            f'[tps]{ self.best_tps:05.2f} TPS[/tps]',
            f'{ format_fluency(self.best_fluency) if has_fluency else "" }',
        )
        console.print(
            '[stats]Worst :[/stats]',
            f'[red]{ format_time(self.worst) }[/red]',
            f'[tps]{ self.worst_tps:05.2f} TPS[/tps]',
            f'{ format_fluency(self.worst_fluency) if has_fluency else "" }',
        )
        self.time_graph()
        self.tps_graph()


class TrainerStatisticsReporter:
    """Computes and displays statistics for a training session."""

    def __init__(
            self,
            session_data: list[tuple[str, Case, int]],
            cases: 'dict[str, CaseTraining] | None' = None,
    ) -> None:
        """
        Initialize trainer statistics from per-training collected data.

        Args:
            session_data: Per-training tuples of case code, case and
                elapsed time.
            cases: Training data of every case, holding the FSRS cards
                as they stand at the end of the session.

        """
        self.session_data = session_data
        self.cases = cases or {}

    def print_summary(self) -> None:
        """Display training session statistics summary."""
        if not self.session_data:
            return

        all_times = [elapsed for _, _, elapsed in self.session_data]
        global_stats = Statistics(all_times)

        case_groups: dict[str, tuple[Case, list[int]]] = {}
        for code, case, elapsed in self.session_data:
            if code not in case_groups:
                case_groups[code] = (case, [])
            case_groups[code][1].append(elapsed)

        console.print('[title]Training summary[/title]')
        console.print(
            '[stats]Count :[/stats]',
            f'[result]{ global_stats.total }[/result]',
        )
        console.print(
            '[stats]Cases :[/stats]',
            f'[result]{ len(case_groups) }[/result]',
        )
        console.print(
            '[stats]Time  :[/stats]',
            f'[result]{ format_time(global_stats.total_time) }[/result]',
        )
        console.print(
            '[stats]Mean  :[/stats]',
            f'[result]{ format_time(global_stats.mean) }[/result]',
        )
        console.print(
            '[stats]Best  :[/stats]',
            f'[green]{ format_time(global_stats.best) }[/green]',
        )
        console.print(
            '[stats]Worst :[/stats]',
            f'[red]{ format_time(global_stats.worst) }[/red]',
        )

        if len(case_groups) < 2:
            return

        table = Table(box=box.SIMPLE)
        table.add_column('Case', width=40)
        table.add_column('Σ', width=3, justify='right')
        table.add_column('Mean', width=5, justify='right')
        table.add_column('Best', width=5, justify='right')
        table.add_column('State', width=8, justify='right')
        table.add_column('Due', width=10, justify='right')

        for code, (case, times) in sorted(case_groups.items()):
            link = format_term_timer_case_url(case)
            if link:
                head = (
                    f'[localhost][link={ link }]{ case.pretty_name }'
                    '[/link][/localhost]'
                )
            else:
                head = case.pretty_name
            stats = Statistics(times)
            case_training = self.cases.get(code)
            card = case_training.fsrs_card if case_training else None
            table.add_row(
                head,
                f'[stats]{ stats.total }[/stats]',
                f'[result]{ format_duration(stats.mean) }[/result]',
                f'[green]{ format_duration(stats.best) }[/green]',
                format_fsrs_state(card),
                format_fsrs_due(card),
            )

        console.print(table)
