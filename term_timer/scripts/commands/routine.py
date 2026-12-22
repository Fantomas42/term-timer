"""Routine command."""
import json
from argparse import Namespace
from pathlib import Path
from typing import TYPE_CHECKING

from rich import box
from rich.table import Table

from term_timer.client.routine import RoutineRunner
from term_timer.constants import ROUTINES_DIRECTORY
from term_timer.interface.console import console

if TYPE_CHECKING:
    from term_timer.routine import SessionConfig


def list_routines() -> int:
    """
    List available routine files from the routines directory.

    Returns:
        Exit code (0 for success).

    """
    routine_files = sorted(ROUTINES_DIRECTORY.glob('*.json'))

    if not routine_files:
        console.print('🤔 No routines found.', style='warning')
        return 0

    table = Table(
        title=f'Routines in { ROUTINES_DIRECTORY }',
        box=box.SIMPLE,
    )
    table.add_column('Name')
    table.add_column('Steps', width=8, justify='right')
    table.add_column('Comment')

    for path in routine_files:
        try:
            config = json.loads(path.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, OSError):
            continue

        sessions = config.get('sessions', [])
        comment = config.get('comment', '')

        session_count = f'[stats]{ len(sessions) }[/stats]'

        table.add_row(
            f'[localhost]{ path.name.replace(".json", "") }[/localhost]',
            session_count,
            f'[comment]{ comment }[/comment]' if comment else '',
        )

    console.print(table)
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
        console.print(
            f'😱 Routine not found: { options.routine_file }',
            style='warning',
        )
        return 1

    try:
        config = json.loads(
            config_path.read_text(encoding='utf-8'),
        )
    except (json.JSONDecodeError, OSError) as error:
        console.print(
            f'😱 Unreadable routine { options.routine_file }: { error }',
            style='warning',
        )
        return 1

    sessions: list[SessionConfig] = config.get('sessions', [])

    if not sessions:
        console.print('🤔 No sessions defined.', style='warning')
        return 0

    return await RoutineRunner(
        sessions,
        options.bluetooth,
        use_gyroscope=options.use_gyroscope,
    ).run()
