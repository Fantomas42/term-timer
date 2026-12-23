"""
Statistics in the terminal.

Everything here draws and nothing computes: the figures come from
``term_timer.stats``, of this process or of the daemon.
"""
from bisect import bisect_right
from datetime import date
from datetime import datetime
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import cast

import plotext as plt
from cubing_algs.annotations import CubeOrientation
from cubing_algs.cases import get_case
from cubing_algs.cases.case import Case
from cubing_algs.vcube import VCube
from rich import box
from rich.table import Table

from term_timer.annotations import CaseReport
from term_timer.annotations import CfopReport
from term_timer.annotations import GraphReport
from term_timer.annotations import ListingReport
from term_timer.annotations import SessionReport
from term_timer.annotations import SummaryReport
from term_timer.config import STATS_GRAPH_SERIES
from term_timer.config import STATS_SOLVE_METRICS
from term_timer.constants import DAILY_DAYS_LISTED
from term_timer.constants import DAILY_DNF_SQUARE
from term_timer.constants import DAILY_ZONE_EDGES
from term_timer.constants import DAILY_ZONE_SQUARES
from term_timer.constants import DNF
from term_timer.constants import GRAPH_CONSOLE_COLORS
from term_timer.constants import GRAPH_CONSOLE_FALLBACK
from term_timer.constants import GRAPH_CONSOLE_LIMIT
from term_timer.constants import MONTH_INITIALS
from term_timer.constants import PLUS_TWO
from term_timer.constants import PUNCHCARD_CELL
from term_timer.constants import PUNCHCARD_STYLES
from term_timer.constants import PUNCHCARD_WEEKS
from term_timer.constants import SECOND
from term_timer.constants import STEP_BAR
from term_timer.constants import WEEK_DAYS
from term_timer.formatter import compute_padding
from term_timer.formatter import format_delta
from term_timer.formatter import format_duration
from term_timer.formatter import format_edge
from term_timer.formatter import format_flag
from term_timer.formatter import format_float
from term_timer.formatter import format_fluency
from term_timer.formatter import format_fsrs_due
from term_timer.formatter import format_fsrs_state
from term_timer.formatter import format_grade
from term_timer.formatter import format_score
from term_timer.formatter import format_session_name
from term_timer.formatter import format_summary_row
from term_timer.formatter import format_term_timer_case_url
from term_timer.formatter import format_term_timer_session_url
from term_timer.formatter import format_time
from term_timer.formatter import sanitize_markup_text
from term_timer.interface.console import console
from term_timer.interface.series import SeriesReporter
from term_timer.printer import print_cube_scrambled
from term_timer.solve import Solve
from term_timer.stats import DailySummary
from term_timer.stats import DrillStatistics
from term_timer.stats import SolveStatistics
from term_timer.stats import Statistics

if TYPE_CHECKING:
    from term_timer.fsrs.storage import CaseTraining
    from term_timer.methods.base import Analyser


def cube_name(size: int) -> str:
    """
    Name a cube.

    Args:
        size: Its size.

    Returns:
        ``3x3x3`` for a size of 3.

    """
    return f'{ size }x{ size }x{ size }'


def local_date(timestamp: int) -> str:
    """
    Spell a date for the one reading it.

    Args:
        timestamp: Epoch seconds.

    Returns:
        The day and the minute, on the clock of the machine.

    """
    return datetime.fromtimestamp(timestamp).astimezone().strftime(
        '%Y-%m-%d %H:%M',
    )


class StatisticsPrinter:
    """
    Draws the reports of ``term_timer.stats``.

    A report may come from the daemon: nothing here needs the solves it
    was made of.
    """

    @staticmethod
    def summary(
            report: SummaryReport,
            prefix: str = '',
            style: str = 'stats',
            *,
            show_title: bool = False,
    ) -> None:
        """
        Display comprehensive statistics summary to the console.

        Shows total solves, timing statistics, averages, and distribution
        histogram formatted for terminal output.

        Mean, median and standard deviation are dropped below two valid
        times: they only repeat the total time of a lone solve.

        Args:
            report: The figures.
            prefix: String to prepend to each line for indentation.
            style: Rich console style name for formatting labels.
            show_title: Whether to display the cube name title.

        """
        if show_title:
            console.print(
                '[title]Statistics for '
                f'{ cube_name(report["cube_size"]) }[/title]',
            )

        total = report['total']
        dnf_count = report['dnf']
        total_display = (
            f'{ total - dnf_count }/{ total }'
            if dnf_count
            else str(total)
        )
        console.print(
            f'[{ style }]{ prefix }Total :[/{ style }]',
            f'[result]{ total_display }[/result]',
        )
        console.print(
            f'[{ style }]{ prefix }Time  :[/{ style }]',
            f'[result]{ format_time(report["time"]) }[/result]',
        )
        if total - dnf_count >= 2:
            console.print(
                f'[{ style }]{ prefix }Mean  :[/{ style }]',
                f'[result]{ format_time(report["mean"]) }[/result]',
            )
            console.print(
                f'[{ style }]{ prefix }Median:[/{ style }]',
                f'[result]{ format_time(report["median"]) }[/result]',
            )
            console.print(
                f'[{ style }]{ prefix }Stdev :[/{ style }]',
                f'[result]'
                f'{ format_time(report["stdev"], allow_dnf=False) }'
                f'[/result]',
            )
        if total >= 2:
            mb3, mw3 = report['mb3'], report['mw3']
            if mb3 is not None and mw3 is not None:
                console.print(
                    f'[{ style }]{ prefix }Best  :[/{ style }]',
                    f'[green]{ format_time(report["best"]) }[/green]',
                    f'[{ style }]MB3  :[/{ style }]',
                    f'[result]{ format_time(mb3) }[/result]',
                    format_delta(mb3 - report['best']),
                )
                console.print(
                    f'[{ style }]{ prefix }Worst :[/{ style }]',
                    f'[red]{ format_time(report["worst"]) }[/red]',
                    f'[{ style }]MW3  :[/{ style }]',
                    f'[result]{ format_time(mw3) }[/result]',
                    format_delta(mw3 - report['worst']),
                )
            else:
                console.print(
                    f'[{ style }]{ prefix }Best  :[/{ style }]',
                    f'[green]{ format_time(report["best"]) }[/green]',
                )
                console.print(
                    f'[{ style }]{ prefix }Worst :[/{ style }]',
                    f'[red]{ format_time(report["worst"]) }[/red]',
                )
        for series in report['series']:
            kind, size = series['kind'], series['size']
            value, best = series['value'], series['best']
            token = f'{ kind }{ size }'
            value_style = SeriesReporter.series_style(token)
            label = SeriesReporter.series_label(kind, size)
            console.print(
                f'[{ style }]{ prefix }{ label:<6}:[/{ style }]',
                f'[{ value_style }]{ format_time(value) }[/{ value_style }]',
                f'[{ style }]Best :[/{ style }]',
                f'[result]{ format_time(best) }[/result]',
                format_delta(value - best),
            )

        if total > 1 and report['distribution']:
            StatisticsPrinter.distribution(report, prefix, style)

    @staticmethod
    def distribution(
            report: SummaryReport, prefix: str, style: str,
    ) -> None:
        """
        Display how the times are spread, one bar per slice.

        Args:
            report: The figures.
            prefix: String to prepend to each line for indentation.
            style: Rich console style name for formatting labels.

        """
        rows = report['distribution']
        max_count = compute_padding(max(row['count'] for row in rows))
        max_edge = max(row['edge'] for row in rows)
        decimals = 1 if any(
            row['edge'] != int(row['edge']) for row in rows
        ) else 0
        total_percent = 0.0

        for row in rows:
            percent = row['count'] / report['total']
            total_percent += percent
            edge = format_edge(row['edge'], max_edge, decimals)

            start = f'[{ style }]{ row["count"]!s:{" "}>{max_count}} '
            start += f'([edge]{ edge }[/edge])'
            start = start.ljust(26 + len(prefix))

            console.print(
                f'{ start }:[/{ style }]',
                f'[bar]{ round(percent * STEP_BAR) * " " }[/bar]'
                f'{ (STEP_BAR - round(percent * STEP_BAR)) * " " }'
                f'[result]{ percent * 100:05.2f}%[/result]   ',
                f'[percent]{ total_percent * 100:05.2f}%[/percent]',
            )

    @staticmethod
    def graph(report: GraphReport, title: str = '') -> None:
        """
        Display a terminal-based graph of solve times and trends.

        Plots individual solve times along with their rolling averages
        (capped to the first two) to visualize performance trends over
        the session.

        Nothing is drawn below two valid times: a single point carries
        no trend.

        Args:
            report: The times and their averages.
            title: Title of the graph.

        """
        times = report['times']
        if sum(1 for time in times if time) < 2:
            return

        plt.clear_figure()

        # A DNF is a gap in its line
        plot_times = [time / SECOND if time else None for time in times]

        plt.plot(
            plot_times,
            marker='braille',
            label='Time',
            color=45,
        )

        for series in report['series'][:GRAPH_CONSOLE_LIMIT]:
            values = [
                value / SECOND if value else None
                for value in series['values']
            ]
            if any(values):
                token = f'{ series["kind"] }{ series["size"] }'
                plt.plot(
                    values,
                    marker='braille',
                    label=token.upper(),
                    color=GRAPH_CONSOLE_COLORS.get(
                        token, GRAPH_CONSOLE_FALLBACK,
                    ),
                )

        plt.title(title or f'Tendencies for { cube_name(report["cube_size"]) }')
        plt.plot_size(height=25)

        n = len(times)
        step = max(1, n // 10)
        xticks = list(range(step, n + 1, step))
        if n not in xticks:
            xticks.append(n)
        plt.xticks(xticks)

        plt.canvas_color('default')
        plt.axes_color('default')
        plt.ticks_color((0, 175, 255))
        plt.ticks_style('bold')

        plt.show()

    @staticmethod
    def listing(report: ListingReport) -> None:
        """
        Display a formatted list of solves to the console.

        Args:
            report: The solves found.

        """
        size = report['cube_size']
        console.print(f'[title]Listing for { cube_name(size) }[/title]')

        if not report['matched']:
            console.print(
                'No solves match the specified filters.',
                style='warning',
            )
            return

        max_count = compute_padding(report['total']) + 1

        for solve in report['solves']:
            index = f'#{ solve["rank"] }'
            link = format_term_timer_session_url(size, solve['session'])

            header = (
                f'[localhost][link={ link }{ solve["id"] }/]'
                f'{ index:{" "}>{max_count}}'
                '[/link][/localhost]'
            )

            time_klass = 'result'
            if solve['final_time'] == report['best']:
                time_klass = 'success'
            elif solve['final_time'] == report['worst']:
                time_klass = 'warning'

            footer = ''
            if solve['flag']:
                footer += format_flag(solve['flag'])
                footer += ' '
            if solve['comment']:
                footer += '[comment]*[/comment]'

            console.print(
                header,
                f'[{ time_klass }]{ format_time(solve["time"]) }'
                f'[/{ time_klass }]',
                f'[date]{ local_date(solve["date"]) }[/date]',
                f'[consign]{ sanitize_markup_text(solve["scramble"]) }'
                '[/consign]',
                footer,
            )

    @staticmethod
    def detail(  # ruff: ignore[complex-structure, too-many-branches, too-many-parameters, too-many-locals, too-many-statements]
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
        console.print(
            f'[title]Detail for { cube_name(solve.cube_size) } '
            f'#{ solve.solve_id }[/title]',
        )
        console.print(
            '[stats]Time       :[/stats] '
            f'[time]{ format_time(solve.time) }[/time]',
            format_flag(solve.flag),
        )
        console.print(
            '[stats]Date       :[/stats] '
            f'[date]{ local_date(solve.date) }[/date]',
        )
        session = sanitize_markup_text(format_session_name(solve.session))
        console.print(
            f'[stats]Session    :[/stats] [session]{ session }[/session]',
        )
        if solve.device:
            console.print(
                '[stats]Cube       :[/stats] '
                f'[device]{ solve.device }[/device]',
            )
        if solve.timer:
            console.print(
                '[stats]Timer      :[/stats] '
                f'[timer]{ solve.timer }[/timer]',
            )

        if solve.analysable:
            solve_score = cast('float', solve.score)
            grade = format_grade(solve_score)
            grade_klass = grade.lower()
            grade_line = (
                f' [grade_{ grade_klass }]'
                f'{ grade:<2}'
                f'[/grade_{ grade_klass }]'
                f' { format_score(solve_score) }'
            )
            console.print(f'[stats]Grade      :[/stats]{ grade_line }')

            method_applied = cast('Analyser', solve.method_applied)
            method_score = method_applied.score
            grade = format_grade(method_score)
            grade_klass = grade.lower()
            grade_line = (
                f' [grade_{ grade_klass }]'
                f'{ grade:<2}'
                f'[/grade_{ grade_klass }]'
                f' { format_score(method_score) }'
            )
            console.print(
                f'[stats]Grade { solve.method_analyser.name:<5}:[/stats]'
                f'{ grade_line }',
            )

            recognition_time = format_time(
                solve.recognition_time,
                allow_dnf=False,
            )
            recog_klass = method_applied.normalize_value(
                'solve', 'recognition',
                solve.recognition_percent, 'recognition-p',
            )
            console.print(
                '[stats]Recognition:[/stats] '
                f'[result]{ recognition_time }[/result]'
                f' [{ recog_klass }]'
                f'{ solve.recognition_percent:.2f}%'
                f'[{ recog_klass }]',
            )

            execution_time = format_time(
                solve.execution_time,
                allow_dnf=False,
            )
            exec_klass = method_applied.normalize_value(
                'solve', 'execution',
                solve.execution_percent, 'execution-p',
            )
            console.print(
                '[stats]Execution  :[/stats] '
                f'[result]{ execution_time }[/result]'
                f' [{ exec_klass }]'
                f'{ solve.execution_percent:.2f}%'
                f'[{ exec_klass }]',
            )

            metric_string = '[stats]Metrics    :[/stats] '
            for metric in STATS_SOLVE_METRICS:
                value = solve.metrics[metric]
                metric_string += (
                    f'[{ metric }]{ value } { metric.upper() }[/{ metric }] '
                )
            metric_string += f'[tps]{ solve.tps:.2f} TPS[/tps] '

            console.print(metric_string)

            missed_string = '[stats]Overhead   :[/stats] '
            all_missed_moves = solve.all_missed_moves
            execution_missed_moves = solve.execution_missed_moves
            transition_missed_moves = solve.transition_missed_moves
            if all_missed_moves:
                missed_string += (
                    f'[warning]{ all_missed_moves } QTM[/warning]'
                )
                if execution_missed_moves:
                    missed_string += (
                        ' [exec-overhead]'
                        f'(+{ execution_missed_moves } execution)'
                        '[/exec-overhead]'
                    )
                if transition_missed_moves:
                    missed_string += (
                        ' [trans-overhead]'
                        f'(+{ transition_missed_moves } transition)'
                        '[/trans-overhead]'
                    )
            else:
                missed_string += '[success]Optimal execution[/success]'

            console.print(missed_string)

            fluency_string = '[stats]Fluency    :[/stats] '
            fluency = solve.fluency

            if fluency > 0:
                fluency_string += format_fluency(fluency)
            else:
                fluency_string += '[result]N/A[/result]'

            console.print(fluency_string)

            pauses_string = '[stats]Pauses     :[/stats] '
            if solve.execution_pauses:
                pauses_string += (
                    f'[caution]{ solve.execution_pauses }[/caution]'
                )
            else:
                pauses_string += '[success]None[/success]'

            console.print(pauses_string)

            if solve.rotations:
                rotations_string = '[stats]Rotations  :[/stats] '
                if solve.rotations > 3:
                    rotations_string += (
                        f'[warning]{ solve.rotations }[/warning]'
                    )
                else:
                    rotations_string += (
                        f'[caution]{ solve.rotations }[/caution]'
                    )

                console.print(rotations_string)

            aufs_string = '[stats]Adjusts UF :[/stats] '
            if solve.aufs > 5:
                aufs_string += (
                    f'[warning]{ solve.aufs }[/warning]'
                )
            elif solve.aufs > 2:
                aufs_string += (
                    f'[caution]{ solve.aufs }[/caution]'
                )
            elif solve.aufs:
                aufs_string += (
                    f'[success]{ solve.aufs }[/success]'
                )
            else:
                aufs_string += '[success]None[/success]'

            console.print(aufs_string)

        if solve.comment:
            console.print(
                '[stats]Comment    :[/stats] '
                f'[comment]{ sanitize_markup_text(solve.comment) }'
                '[/comment]',
            )

        console.print(
            '[stats]Scramble   :[/stats] '
            f'[consign]{ sanitize_markup_text(str(solve.scramble)) }'
            '[/consign]',
        )
        if show_cube:
            cube = VCube(size=solve.cube_size)
            cube.rotate(solve.scramble)

            print_cube_scrambled(
                cube, 'UF', solve.scramble,
            )

        if solve.advanced:
            if show_reconstruction:
                console.print(
                    '[title]Reconstruction '
                    f'{ solve.method_analyser.name }[/title]',
                    f'[localhost][link={ solve.link_term_timer }]'
                    'Term-Timer[/link][/localhost]',
                    f'[algcubing][link={ solve.link_alg_cubing }]'
                    'alg.cubing.net[/link][/algcubing]',
                    f'[cubedb][link={ solve.link_cube_db }]'
                    'cubedb.net[/link][/cubedb]',
                )
                console.print(solve.method_line, end='')
            if show_time_graph:
                solve.time_graph()
            if show_tps_graph:
                solve.tps_graph()
            if show_fluency_graph:
                solve.fluency_graph()
            if show_recognition_graph:
                solve.recognition_graph()
            if show_highlights:
                console.print(solve.highlights())
            if show_doctor:
                console.print(solve.diagnostics())

    @staticmethod
    def case_table(step: str, reports: list[CaseReport],
                   sorting: str, ordering: str) -> None:
        """
        Display a formatted table of case statistics.

        Creates a Rich table showing detailed statistics for algorithm
        cases (e.g., OLL, PLL) with timing, frequency, and performance
        metrics.

        Args:
            step: Step of the cases (e.g., 'oll', 'pll').
            reports: Statistics of the cases.
            sorting: Column name to sort by.
            ordering: Sort direction, either 'asc' or 'desc'.

        """
        table = Table(title=f'{ step.upper() }s', box=box.SIMPLE)
        table.add_column('Case', width=10)
        table.add_column('Σ', width=3)
        table.add_column('Freq.', width=5, justify='right')
        table.add_column('Prob.', width=5, justify='right')
        table.add_column('Reco.', width=5, justify='right')
        table.add_column('Exec.', width=5, justify='right')
        table.add_column('Time', width=5, justify='right')
        table.add_column('Ao5', width=5, justify='right')
        table.add_column('Ao12', width=5, justify='right')
        table.add_column('QTM', width=5, justify='right')
        table.add_column('TPS', width=5, justify='right')
        table.add_column('eTPS', width=5, justify='right')

        def sort_key(report: CaseReport) -> tuple[int | float, str]:
            if sorting == 'case':
                return (0, report['case'])

            value = cast('int | float | None', report[sorting])  # type: ignore[literal-required]
            return (-1 if value is None else value, report['case'])

        for report in sorted(
                reports, key=sort_key, reverse=ordering == 'desc',
        ):
            case = get_case(step, report['case'])
            percent_klass = (
                report['frequency'] > case.probability
                and 'green'
            ) or 'red'

            link = format_term_timer_case_url(case)
            head = (
                f'[localhost][link={ link }]{ case.name }'
                '[/link][/localhost]'
            )

            if 'SKIP' in report['case']:
                head = '[skipped]SKIPPED[/skipped]'

            count = report['count']

            ao5 = '[muted]N/A[/muted]'
            if report['ao5']:
                ao5 = f'[ao5]{ format_duration(report["ao5"]) }[/ao5]'

            ao12 = '[muted]N/A[/muted]'
            if report['ao12']:
                ao12 = f'[ao12]{ format_duration(report["ao12"]) }[/ao12]'

            table.add_row(
                head,
                f'[stats]{ count!s }[/stats]',
                f'[{ percent_klass }]'
                f'{ (report["frequency"] * 100):.2f}%'
                f'[/{ percent_klass }]',
                '[percent]'
                f'{ (case.probability * 100):.2f}%'
                '[/percent]',
                '[recognition]' +
                format_duration(int(report['recognition'])) +
                '[/recognition]',
                '[execution]' +
                format_duration(int(report['execution'])) +
                '[/execution]',
                '[duration]' +
                format_duration(int(report['time'])) +
                '[/duration]',
                ao5,
                ao12,
                f'[moves]{ report["qtm"]:.2f}[/moves]',
                f'[tps]{ report["tps"]:.2f}[/tps]',
                f'[tps-e]{ report["etps"]:.2f}[/tps-e]',
            )
        console.print(table)

    @classmethod
    def cfop(cls, report: CfopReport, *,
             oll_only: bool = False, pll_only: bool = False,
             sorting: str = 'count', ordering: str = 'asc') -> None:
        """
        Display CFOP method analysis with OLL/PLL case statistics.

        Shows detailed case-by-case statistics for the CFOP solving method,
        including overall grade and performance metrics.

        Args:
            report: Statistics of the cases, by step.
            oll_only: Whether to show only OLL statistics.
            pll_only: Whether to show only PLL statistics.
            sorting: Column name to sort cases by.
            ordering: Sort direction, either 'asc' or 'desc'.

        """
        cases = report['cases']
        if not pll_only and 'oll' in cases:
            cls.case_table('oll', cases['oll'], sorting, ordering)
        if not oll_only and 'pll' in cases:
            cls.case_table('pll', cases['pll'], sorting, ordering)

        mean = report['mean']
        grade = format_grade(mean)
        grade_klass = grade.lower()
        grade_line = (
                f' [grade_{ grade_klass }]'
                f'{ grade }'
                f'[/grade_{ grade_klass }]'
            )
        console.print(
            f'[title]Grade CFOP :[/title]{ grade_line } ({ mean:.2f})',
        )

    @staticmethod
    def index(sessions: list[SessionReport]) -> None:
        """
        Display a table of the sessions of each cube size.

        Args:
            sessions: The sessions, those of a cube next to each other.

        """
        by_cube: dict[int, list[SessionReport]] = {}
        for session in sessions:
            by_cube.setdefault(session['cube_size'], []).append(session)

        for cube, reports in by_cube.items():
            table = Table(
                title=f'Cube { cube_name(cube) }',
                box=box.SIMPLE,
            )
            table.add_column('Name', width=30)
            table.add_column('Total', width=5, justify='right')
            table.add_column('Bluetooth', width=7, justify='right')
            table.add_column('Last solve', width=16)
            table.add_column('Best', width=10)

            for report in reports:
                name = report['name']
                url = format_term_timer_session_url(cube, name)
                connected_percent = format_float(
                    report['advanced'] / report['total'] * 100,
                )

                table.add_row(
                    f'[localhost][link={ url }]'
                    f'{ sanitize_markup_text(format_session_name(name)) }'
                    '[/link][/localhost]',
                    f'[result]{ report["total"] }[/result]',
                    f'[bluetooth]{ connected_percent }%[/bluetooth]',
                    f'[date]{ local_date(report["last"]) }[/date]',
                    f'[time]{ format_time(report["best"]) }[/time]',
                )
            console.print(table)


class SolveStatisticsReporter(SolveStatistics):
    """Statistics of solves at hand, computed and drawn at once."""

    def print_summary(
            self,
            prefix: str = '',
            style: str = 'stats',
            *,
            show_title: bool = False,
    ) -> None:
        """
        Compute and display the summary of the solves.

        Args:
            prefix: String to prepend to each line for indentation.
            style: Rich console style name for formatting labels.
            show_title: Whether to display the cube name title.

        """
        StatisticsPrinter.summary(
            self.summary_report(), prefix, style, show_title=show_title,
        )

    def graph(self, title: str = '') -> None:
        """
        Compute and display the trends of the solves.

        Args:
            title: Title of the graph.

        """
        StatisticsPrinter.graph(
            self.graph_report(STATS_GRAPH_SERIES[:GRAPH_CONSOLE_LIMIT]),
            title,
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
            console.print(
                f'Invalid solve #{ solve_id }',
                style='warning',
            )
            return

        solve.method_name = method
        solve.orientation = orientation
        solve.disable_rotations = disable_rotations

        StatisticsPrinter.detail(solve, **shown)

    def attempts_listing(self) -> None:
        """
        List the attempts recorded on a fixed scramble, oldest first.

        Every attempt shares the scramble of the file, so the scramble
        column of the general listing would repeat itself on each line
        and is dropped: what is left reads as the log of the round.

        The penalty travels in the time itself — a DNF reads DNF, a +2
        reads its penalised time — so no flag column trails the lines
        either. The index is the position of the attempt in the file,
        the very one ``detail`` takes as argument.
        """
        max_count = compute_padding(len(self.stack)) + 1

        console.print('[title]Solve Attempts[/title]')

        for index, solve in enumerate(self.stack, start=1):
            time_klass = 'result'
            if solve.flag == DNF:
                time_klass = 'dnf'
            elif solve.flag == PLUS_TWO:
                time_klass = 'plus-two'
            elif solve.final_time == self.best:
                time_klass = 'success'
            elif solve.final_time == self.worst:
                time_klass = 'warning'

            console.print(
                f'[localhost]{ f"#{ index }":{" "}>{ max_count }}[/localhost]',
                f'[{ time_klass }]{ format_time(solve.final_time) }'
                f'[/{ time_klass }]',
                f'[muted]{ local_date(solve.date) }[/muted]',
            )


class DailySummaryReporter(DailySummary):
    """
    Formats and displays the participation summary of daily sessions.

    Renders the summary to the console and a day to its share card.
    """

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

    def print_summary(self, prefix: str = '', style: str = 'stats') -> None:
        """
        Display attendance and streak statistics to the console.

        Values are laid out on two columns of labelled cells, a third
        column holding the detail qualifying the line.

        Args:
            prefix: String to prepend to each line for indentation.
            style: Rich console style name for formatting labels.

        """
        if not self.played_days:
            return

        console.print(
            f'[title]Daily summary for { self.cube_name }[/title]',
        )
        console.print(
            format_summary_row(
                (
                    ('Days', str(len(self.played_days)), 'result'),
                    ('Solves', str(self.total_solves), 'result'),
                ),
                f'[detail]{ self.solves_per_day:.2f} per day[/detail]',
                prefix, style,
            ),
        )
        console.print(
            format_summary_row(
                (
                    ('Since', str(self.played_days[0]), 'result'),
                    ('Span', f'{ self.span } days', 'result'),
                ),
                f'[detail]{ (self.participation * 100):05.2f}% played[/detail]',
                prefix, style,
            ),
        )
        console.print(
            format_summary_row(
                (
                    ('Streak', str(len(self.current_streak)), 'result'),
                    ('Record', str(len(self.longest_streak)), 'result'),
                ),
                f'[detail]{ self.longest_streak[0] } → '
                f'{ self.longest_streak[-1] }[/detail]',
                prefix, style,
            ),
        )
        if self.days_since_last:
            plural = 's' if self.days_since_last > 1 else ''
            ago = f'{ self.days_since_last } day{ plural }'
        else:
            ago = 'today'

        if self.daily_done:
            badge = '[success]✅ Daily done[/success]'
        else:
            badge = '[caution]⏳ Daily pending[/caution]'

        console.print(
            format_summary_row(
                (
                    ('Last', str(self.played_days[-1]), 'result'),
                    ('Ago', ago, 'result'),
                ),
                badge,
                prefix, style,
            ),
        )

        if self.best_day and self.worst_day:
            best_day, best_time = self.best_day
            worst_day, worst_time = self.worst_day
            console.print(
                format_summary_row(
                    (
                        ('Best', format_time(best_time), 'green'),
                        ('Day', str(best_day), 'result'),
                    ),
                    prefix=prefix, style=style,
                ),
            )
            console.print(
                format_summary_row(
                    (
                        ('Worst', format_time(worst_time), 'red'),
                        ('Day', str(worst_day), 'result'),
                    ),
                    prefix=prefix, style=style,
                ),
            )

    def punchcard_cell(self, day: date) -> str:
        """
        Render a single punchcard cell for a day.

        Args:
            day: Day to render.

        The day in progress is not a missed day while its daily is still
        open: it keeps the dot of an unplayed day, in the caution style.

        Returns:
            Rich markup of the cell, blanks outside of the window.

        """
        width = len(PUNCHCARD_CELL)

        if not self.played_days[0] <= day <= self.today:
            return ' ' * width

        if day not in self.days:
            cell_style = 'caution' if day == self.today else 'muted'
            return f'[{ cell_style }]{ "·" * width }[/{ cell_style }]'

        cell_style = PUNCHCARD_STYLES[self.punchcard_level(day)]

        return f'[{ cell_style }]{ PUNCHCARD_CELL }[/{ cell_style }]'

    @staticmethod
    def punchcard_header(weeks: list[date]) -> str:
        """
        Render the month header of the punchcard.

        Args:
            weeks: First day of each displayed week.

        Returns:
            Header string marking the initial of each starting month.

        """
        header = ''
        month = 0

        for week in weeks:
            initial = (
                week.month != month and MONTH_INITIALS[week.month - 1]
            ) or ' '
            header += initial.ljust(len(PUNCHCARD_CELL))
            month = week.month

        return header

    def punchcard(self, weeks_limit: int = PUNCHCARD_WEEKS) -> None:
        """
        Display a participation punchcard, one column per week.

        Args:
            weeks_limit: Maximum number of weeks displayed, the most
                recent ones being kept.

        """
        if not self.played_days:
            return

        first = self.played_days[0]
        cursor = first - timedelta(days=first.weekday())

        weeks = []
        while cursor <= self.today:
            weeks.append(cursor)
            cursor += timedelta(days=7)

        weeks = weeks[-weeks_limit:]

        console.print(
            '   ',
            f'[result]{ self.punchcard_header(weeks) }[/result]',
        )

        for index, label in enumerate(WEEK_DAYS):
            cells = ''.join(
                self.punchcard_cell(week + timedelta(days=index))
                for week in weeks
            )
            console.print(f'[date]{ label }[/date]', cells)

    def days_table(self, limit: int = DAILY_DAYS_LISTED) -> None:
        """
        Display a table of the most recent played days.

        Args:
            limit: Maximum number of played days displayed.

        """
        if not self.days:
            return

        table = Table(box=box.SIMPLE)
        table.add_column('Date', width=10)
        table.add_column('Day', width=3)
        table.add_column('Total', width=5, justify='right')
        table.add_column('Mean', width=9, justify='right')
        table.add_column('Best', width=9, justify='right')

        for day, stats in list(self.days.items())[-limit:]:
            table.add_row(
                f'[localhost]{ day }[/localhost]',
                f'[date]{ WEEK_DAYS[day.weekday()] }[/date]',
                f'[result]{ stats.total }[/result]',
                f'[stats]{ format_time(stats.mean) }[/stats]',
                f'[time]{ format_time(stats.best) }[/time]',
            )

        console.print(table)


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
