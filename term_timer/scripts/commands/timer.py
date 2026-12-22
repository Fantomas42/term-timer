"""Timer command: the terminal client of the daemon."""
from argparse import Namespace
from pathlib import Path
from typing import Any

from term_timer.bluetooth.replay import load_replay
from term_timer.client.solve import SolveClient
from term_timer.config import CUBE_ORIENTATION
from term_timer.exceptions import ReplayError
from term_timer.in_out import load_scrambles
from term_timer.interface.console import console


def session_request(
        options: Namespace, session: str, scrambles: list[str],
) -> dict[str, Any]:
    """
    Spell the command line the way the daemon takes a session.

    Everything is said, the configuration of this command being the one
    the solver sees: the daemon may have read its own before a change.

    Args:
        options: The command line.
        session: Name of the session.
        scrambles: The scrambles to go through, if any.

    Returns:
        The options of the session.

    """
    return {
        'cube_size': options.cube,
        'free_play': options.free_play,
        'session': session,
        'solves': options.solves,
        'countdown': options.countdown,
        'method': options.method,
        'orientation': (
            CUBE_ORIENTATION if options.orientation == 'auto'
            else options.orientation
        ),
        'show_steps': options.show_steps,
        'scramble': options.scramble,
        'scrambles': scrambles,
        'seed': options.seed,
        'iterations': options.iterations,
        'easy_cross': options.easy_cross,
        'x_cross': options.x_cross,
        'edges_oriented': options.edges_oriented,
    }


async def timer(options: Namespace) -> int:
    """
    Run speedcubing timer with scrambles and solve tracking.

    Returns:
        Exit code (0 for success).

    """
    replay = None
    scrambles: list[str] = []
    session = options.session

    if options.replay:
        try:
            replay = load_replay(options.replay)
        except ReplayError as error:
            console.print('😱', str(error), style='warning')
            return 1
        scrambles = [solve['scramble'] for solve in replay['solves']]
    elif options.scrambles_file:
        path = Path(options.scrambles_file)
        scrambles = [str(moves) for moves in load_scrambles(path)]
        if not scrambles:
            console.print(
                f'🤔 No scrambles in { path.name }.', style='warning',
            )
            return 0
        session = '-'.join(
            part for part in (session, f'scrambles-{ path.stem }')
            if part
        )

    return await SolveClient(
        options, session_request(options, session, scrambles), replay,
    ).run()
