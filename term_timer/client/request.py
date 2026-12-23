"""Command lines, spelled the way the daemon takes a session."""
from argparse import Namespace
from datetime import date
from datetime import datetime
from typing import Any

from cubing_algs.constants import DEFAULT_CUBE_SIZE

from term_timer.config import CUBE_ORIENTATION
from term_timer.config import TRAINER_FSRS
from term_timer.config import TRAINER_FSRS_RATING


def complete_options(options: Namespace, method: str) -> Namespace:
    """
    Complete the command line of a training as the one of a solve.

    Args:
        options: The command line of a training or of a drill.
        method: Method of its steps.

    Returns:
        The same, what it never shows being off.

    """
    return Namespace(**{
        'cube': DEFAULT_CUBE_SIZE,
        'countdown': 0,
        'free_play': False,
        'method': method,
        'show_cube': False,
        'show_steps': False,
        'show_reconstruction': False,
        'show_highlights': False,
        'show_doctor': False,
        'show_time_graph': False,
        'show_tps_graph': False,
        'show_fluency_graph': False,
        'show_recognition_graph': False,
        **vars(options),
    })


def parse_date(raw: str) -> date:
    """
    Parse a YYYY-MM-DD string into a date, defaulting to today.

    Returns:
        Parsed date or today's date.

    """
    if raw:
        return datetime.strptime(raw, '%Y-%m-%d').date()  # ruff: ignore[call-datetime-strptime-without-zone]
    return date.today()  # ruff: ignore[call-date-today]


def attempt_request(options: Namespace, solves: int) -> dict[str, Any]:
    """
    Spell what every solving session is asked.

    Everything is said, the configuration of this command being the one
    the solver sees: the daemon may have read its own before a change.

    Args:
        options: The command line.
        solves: Attempts to do, 0 for no limit.

    Returns:
        The options common to every kind of session.

    """
    return {
        'cube_size': options.cube,
        'free_play': options.free_play,
        'solves': solves,
        'countdown': options.countdown,
        'method': options.method,
        'orientation': (
            CUBE_ORIENTATION if options.orientation == 'auto'
            else options.orientation
        ),
        'show_steps': options.show_steps,
    }


def race_request(options: Namespace, **target: Any) -> dict[str, Any]:  # ruff: ignore[any-type]
    """
    Spell the command line of a race the way the daemon takes it.

    Args:
        options: The command line.
        target: What is raced.

    Returns:
        The options of the session.

    """
    return {**attempt_request(options, options.attempts), **target}


def cases_request(options: Namespace) -> dict[str, Any]:
    """
    Spell which cases a training goes through.

    Args:
        options: The command line.

    Returns:
        The options choosing the cases.

    """
    return {
        'step': options.step,
        'cases': options.case_codes,
        'filter': options.filters,
        'state': options.states,
        'oldest': options.oldest,
        'slowest': options.slowest,
        'random': options.random,
        'seed': options.seed,
    }


def training_request(options: Namespace) -> dict[str, Any]:
    """
    Spell the command line of a training the way the daemon takes it.

    Args:
        options: The command line.

    Returns:
        The options of the session.

    """
    return {
        'cube_size': DEFAULT_CUBE_SIZE,
        'free_play': options.free_play,
        'solves': options.trainings,
        'orientation': options.orientation,
        'new_cases': options.new_cases,
        'fsrs': TRAINER_FSRS,
        'rating': 'manual' if TRAINER_FSRS_RATING == 'manual' else 'auto',
        **cases_request(options),
    }


def drill_request(options: Namespace) -> dict[str, Any]:
    """
    Spell the command line of a drill the way the daemon takes it.

    Args:
        options: The command line.

    Returns:
        The options of the session.

    """
    return {
        'cube_size': DEFAULT_CUBE_SIZE,
        'free_play': False,
        'solves': options.times,
        'countdown': options.countdown,
        'orientation': options.orientation,
        'algorithm': options.algorithm,
        'duration': options.duration,
    }


def session_request(
        options: Namespace, session: str, scrambles: list[str],
) -> dict[str, Any]:
    """
    Spell the command line the way the daemon takes a session.

    Args:
        options: The command line.
        session: Name of the session.
        scrambles: The scrambles to go through, if any.

    Returns:
        The options of the session.

    """
    return {
        **attempt_request(options, options.solves),
        'session': session,
        'scramble': options.scramble,
        'scrambles': scrambles,
        'seed': options.seed,
        'iterations': options.iterations,
        'easy_cross': options.easy_cross,
        'x_cross': options.x_cross,
        'edges_oriented': options.edges_oriented,
    }
