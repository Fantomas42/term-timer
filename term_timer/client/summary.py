"""What is said of a session once it is over."""
from argparse import Namespace
from functools import partial

from term_timer.aggregator import SolvesDoctorAggregator
from term_timer.constants import DOCTOR_SESSION_BASELINE_MIN
from term_timer.formatter import plural
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.doctor import DoctorView
from term_timer.interface.screens.doctor import draw_doctor
from term_timer.interface.screens.doctor import plain_doctor
from term_timer.interface.screens.notice import parting
from term_timer.interface.stats import SolveStatisticsReporter
from term_timer.solve import Solve


def print_session_doctor(
    method_name: str,
    stack_done: list[Solve],
    history: list[Solve],
) -> None:
    """
    Print the aggregated doctor report of the solves just done.

    Displayed when the round has more than two analysable solves. Trend
    markers compare the round against a baseline of the analysable solves
    preceding it, sized as max(round size, DOCTOR_SESSION_BASELINE_MIN).
    When fewer than DOCTOR_SESSION_BASELINE_MIN prior solves are
    available the baseline is too thin, so no trend is shown.

    Args:
        method_name: Method used to analyse the solves.
        stack_done: Solves of the round that just ended.
        history: Solves of the session preceding the round.

    """
    analysable_done = [solve for solve in stack_done if solve.analysable]
    if len(analysable_done) <= 2:
        return

    aggregator = SolvesDoctorAggregator(method_name, analysable_done)
    if not aggregator.results['total']:
        return

    previous = None
    earlier_analysable = [solve for solve in history if solve.analysable]
    baseline_size = max(len(analysable_done), DOCTOR_SESSION_BASELINE_MIN)
    previous_window = earlier_analysable[-baseline_size:]
    if len(previous_window) >= DOCTOR_SESSION_BASELINE_MIN:
        previous = SolvesDoctorAggregator(
            method_name, previous_window,
        ).results

    view = DoctorView(
        aggregator.results, analysable_done[0].cube_size,
        f'last { plural(aggregator.results["total"], "solve") }',
        previous=previous,
    )
    SCREEN.present(*parting())
    SCREEN.present(
        partial(draw_doctor, view), partial(plain_doctor, 'doctor', view),
    )


def print_step_summary(
        options: Namespace, name: str, stack_done: list[Solve],
) -> None:
    """
    Print the statistics of the step of a routine, when it wants them.

    Args:
        options: The options of the step.
        name: The session.
        stack_done: Solves of the step.

    """
    if options.show_stats and len(stack_done) > 1:
        SolveStatisticsReporter(options.cube, stack_done).print_summary(
            'Current round', name,
        )


def print_session_summary(
        options: Namespace,
        name: str,
        stack_done: list[Solve],
        history: list[Solve],
) -> None:
    """
    Print the statistics of a session, then its doctor report.

    Args:
        options: The command line.
        name: The session.
        stack_done: Solves of the round that just ended.
        history: Solves of the session preceding the round, none when
            the daemon cannot tell them.

    """
    if history:
        SolveStatisticsReporter(
            options.cube, [*history, *stack_done],
        ).print_summary('Session', name)

    if len(stack_done) > 1:
        SolveStatisticsReporter(options.cube, stack_done).print_summary(
            'Free play round' if options.free_play else 'Current round',
            name,
        )

    if options.show_doctor:
        print_session_doctor(options.method, stack_done, history)
