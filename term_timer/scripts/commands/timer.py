"""Timer command: the terminal client of the daemon."""
from argparse import Namespace
from pathlib import Path

from term_timer.bluetooth.replay import load_replay
from term_timer.client.request import session_request
from term_timer.client.solve import SolveClient
from term_timer.exceptions import ReplayError
from term_timer.in_out import load_scrambles
from term_timer.interface.console import console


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
