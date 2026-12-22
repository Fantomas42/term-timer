"""Command lines, spelled the way the daemon takes a session."""
from argparse import Namespace
from datetime import date
from datetime import datetime
from typing import Any

from term_timer.config import CUBE_ORIENTATION


def parse_date(raw: str) -> date:
    """
    Parse a YYYY-MM-DD string into a date, defaulting to today.

    Returns:
        Parsed date or today's date.

    """
    if raw:
        return datetime.strptime(raw, '%Y-%m-%d').date()  # noqa: DTZ007
    return date.today()  # noqa: DTZ011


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


def race_request(options: Namespace, **target: Any) -> dict[str, Any]:  # noqa: ANN401
    """
    Spell the command line of a race the way the daemon takes it.

    Args:
        options: The command line.
        target: What is raced.

    Returns:
        The options of the session.

    """
    return {**attempt_request(options, options.attempts), **target}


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
