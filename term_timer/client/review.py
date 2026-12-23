"""What is shown of the attempts made on one scramble."""
from argparse import Namespace
from collections.abc import Iterable
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING
from typing import NamedTuple

from term_timer.aggregator import SolvesDoctorAggregator
from term_timer.formatter import format_cube_option
from term_timer.formatter import format_time
from term_timer.formatter import plural
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.doctor import DoctorView
from term_timer.interface.screens.doctor import draw_doctor
from term_timer.interface.screens.doctor import plain_doctor
from term_timer.interface.screens.ghosts import KEY_SHORT
from term_timer.interface.screens.notice import notice
from term_timer.interface.screens.notice import parting
from term_timer.interface.stats import SolveStatisticsReporter
from term_timer.solve import Solve

if TYPE_CHECKING:
    from term_timer.solve import SolveData


class Subject(NamedTuple):
    """
    The scramble whose attempts are reviewed.

    Attributes:
        title: What it is called on a screen.
        name: What it is called in a file, where nothing is shortened.
        command: What reads its attempts, empty when nothing can.

    """

    title: str
    name: str
    command: str = ''


def daily_subject(day: str, cube_size: int) -> Subject:
    """
    Name the scramble of a day.

    Args:
        day: The day, as ``2026-12-23``.
        cube_size: The cube.

    Returns:
        What it is called, and its command.

    """
    return Subject(
        f'Daily { day }', f'daily { day }',
        f'term-timer daily -d { day }{ format_cube_option(cube_size) }',
    )


def ghost_subject(key: str, label: str, cube_size: int) -> Subject:
    """
    Name the scramble of a ghost.

    Its command takes the key, which stays the same whatever becomes of
    the solve it started from.

    Args:
        key: The key of the scramble.
        label: The rank of that solve, or the beginning of the key.
        cube_size: The cube.

    Returns:
        What it is called, and its command.

    """
    rank = '' if key.startswith(label) else f' ({ label })'

    return Subject(
        f'Ghost { label }', f'ghost { key }{ rank }',
        f'term-timer ghost { key[:KEY_SHORT] }'
        f'{ format_cube_option(cube_size) }',
    )


def read_attempts(
        stored: Iterable['SolveData'], cube_size: int, session: str,
        directory: Path,
) -> list[Solve]:
    """
    Make solves of the attempts the daemon tells.

    Args:
        stored: The attempts, as they are stored.
        cube_size: Size of the cube.
        session: Name of their session.
        directory: Where such sessions are, for the links.

    Returns:
        The solves, numbered in the same order.

    """
    return [
        Solve(
            **data, session=session, cube_size=cube_size,
            solve_id=rank, directory=directory,
        )
        for rank, data in enumerate(stored, 1)
    ]


def race_header(title: str, time: int | None) -> str:
    """
    Build the session header, carrying the time to beat when there is one.

    Args:
        title: The styled title naming the session.
        time: The time of the ghost, None when nothing is raced yet.

    Returns:
        The header line to print.

    """
    if time is None:
        return title

    return f'{ title } [time]{ format_time(time) }[/time]'


def print_scramble_doctor(options: Namespace, stack: list[Solve]) -> None:
    """
    Print the aggregated doctor report of a raced scramble.

    Every attempt of the stack solves the same scramble, so the very
    same cross and the very same pairs get diagnosed over and over: a
    finding recurring at a location names a weakness on that case, where
    a window of varied scrambles would only average one out. It is
    printed from the first attempt on, a lone diagnostic staying worth
    reading.

    Locations remain indexed by step position, not by case, so two
    attempts solving the pairs in a different order do not line their
    F2L slots up. The scramble being fixed makes it far more coherent
    than a regular window, not an identity.

    No trend accompanies it: a fixed scramble has no preceding window of
    its own to compare against.

    Args:
        options: The parsed command options.
        stack: The attempts recorded on the scramble.

    """
    if not options.show_doctor:
        return

    analysable = [solve for solve in stack if solve.analysable]
    if not analysable:
        return

    aggregator = SolvesDoctorAggregator(options.method, analysable)
    total = aggregator.results['total']
    if not total:
        return

    view = DoctorView(
        aggregator.results, options.cube,
        f'{ plural(total, "attempt") } on this scramble',
    )
    SCREEN.present(*parting())
    SCREEN.present(
        partial(draw_doctor, view), partial(plain_doctor, 'doctor', view),
    )


def print_scramble_review(
        options: Namespace,
        stack: list[Solve],
        subject: Subject,
) -> int:
    """
    Print the review of the attempts recorded on a fixed scramble.

    The listing sits between the summary and the tendency graph: the
    aggregate answers how the round went, the listing which attempts
    say so, and the graph draws them. Its ids address the attempts in
    ``--detail``.

    The tendency graph follows the time graph toggle, as the doctor
    follows its own: a command hiding the time graphs of its solves
    hides the one drawing them across the round too.

    Args:
        options: The parsed command options.
        stack: The attempts recorded on the scramble.
        subject: The scramble reviewed.

    Returns:
        Exit code (0 for success).

    """
    stats = SolveStatisticsReporter(options.cube, stack)
    stats.print_summary(
        subject.title, 'one scramble', subject.name, 'attempt',
    )
    stats.attempts_listing(subject.command)

    if options.show_time_graph:
        stats.graph('Tendency', 'attempt')

    print_scramble_doctor(options, stack)

    return 0


def print_scramble_details(
        options: Namespace,
        stack: list[Solve],
) -> int:
    """
    Print the detail of the attempts named by ``--detail``.

    The ids are the ones the review listing prints, a 1-based position
    in the scramble file. An id naming no attempt is reported and the
    remaining ones are still printed, an unusable id in a list being no
    reason to withhold the details that resolve.

    Args:
        options: The parsed command options.
        stack: The attempts recorded on the scramble.

    Returns:
        Exit code (0 for success, 1 if an id names no attempt).

    """
    stats = SolveStatisticsReporter(options.cube, stack)

    code = 0
    for rank, solve_id in enumerate(options.detail):
        if rank:
            SCREEN.present(*parting())
        if solve_id < 1 or solve_id > len(stack):
            SCREEN.present(*notice('bad', f'Invalid solve #{ solve_id }'))
            code = 1
            continue

        stats.detail(
            solve_id,
            options.method,
            options.orientation,
            disable_rotations=False,
            show_highlights=options.show_highlights,
            show_doctor=options.show_doctor,
            show_cube=options.show_cube,
            show_reconstruction=options.show_reconstruction,
            show_tps_graph=options.show_tps_graph,
            show_time_graph=options.show_time_graph,
            show_fluency_graph=options.show_fluency_graph,
            show_recognition_graph=options.show_recognition_graph,
        )

    return code
