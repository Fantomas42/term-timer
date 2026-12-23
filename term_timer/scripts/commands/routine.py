"""Routine command."""
import json
from argparse import Namespace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from term_timer.client.routine import RoutineRunner
from term_timer.constants import ROUTINES_DIRECTORY
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.notice import notice
from term_timer.interface.screens.routines import RoutineRow
from term_timer.interface.screens.routines import draw_routines
from term_timer.interface.screens.routines import plain_routines

if TYPE_CHECKING:
    from term_timer.routine import SessionConfig


def list_routines() -> int:
    """
    List available routine files from the routines directory.

    Returns:
        Exit code (0 for success).

    """
    routines = []
    for path in sorted(ROUTINES_DIRECTORY.glob('*.json')):
        try:
            config = json.loads(path.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, OSError):
            continue

        routines.append(RoutineRow(
            path.name.removesuffix('.json'),
            len(config.get('sessions', [])),
            config.get('comment', ''),
        ))

    if not routines:
        SCREEN.present(*notice(
            'none', f'No routine found in { ROUTINES_DIRECTORY }.',
        ))
        return 0

    place = str(ROUTINES_DIRECTORY)
    SCREEN.present(
        partial(draw_routines, routines, place),
        partial(plain_routines, routines, place),
    )

    return 0


async def routine(options: Namespace) -> int:
    """
    Run a daily practice routine from a JSON config file.

    Returns:
        Exit code (0 for success).

    """
    if not options.routine_file:
        return list_routines()

    if options.routine_file.endswith('.json'):
        config_path = Path(options.routine_file)
    else:
        config_path = ROUTINES_DIRECTORY / f'{ options.routine_file }.json'

    if not config_path.exists():
        SCREEN.present(*notice(
            'bad', f'Routine not found: { options.routine_file }',
        ))
        return 1

    try:
        config = json.loads(
            config_path.read_text(encoding='utf-8'),
        )
    except (json.JSONDecodeError, OSError) as error:
        SCREEN.present(*notice(
            'bad', f'Unreadable routine { options.routine_file }: { error }',
        ))
        return 1

    sessions: list[SessionConfig] = config.get('sessions', [])

    if not sessions:
        SCREEN.present(*notice(
            'none', f'No step defined in routine { options.routine_file }.',
        ))
        return 0

    return await RoutineRunner(
        sessions,
        options.bluetooth,
        use_gyroscope=options.use_gyroscope,
    ).run()
