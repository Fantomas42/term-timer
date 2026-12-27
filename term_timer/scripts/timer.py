"""Main timer application entry point."""
import asyncio
import os
from argparse import Namespace

from term_timer.arguments import COMMAND_RESOLUTIONS
from term_timer.arguments import get_arguments
from term_timer.banner import show_banner
from term_timer.config import ASYNCIO_DEBUG
from term_timer.config import DEBUG
from term_timer.config import DISPLAY_BANNER
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.screen import piped
from term_timer.interface.design.theme import current_theme
from term_timer.interface.screens.notice import notice
from term_timer.logger import LOGGING_PATH
from term_timer.logger import configure_logging
from term_timer.panic import install_panic
from term_timer.scripts.commands.daily import daily
from term_timer.scripts.commands.driller import driller
from term_timer.scripts.commands.ghost import ghost
from term_timer.scripts.commands.manage import manage
from term_timer.scripts.commands.reset import reset
from term_timer.scripts.commands.routine import routine
from term_timer.scripts.commands.timer import timer
from term_timer.scripts.commands.tools import tools
from term_timer.scripts.commands.trainer import trainer

BANNER_MODES = {
    'ghost': 'Ghost',
    'daemon': 'Daemon',
    'daily': 'Daily',
    'battle': 'Battle',
    'drill': 'Drilling',
    'routine': 'Routine',
    'serve': 'Server',
    'solve': 'Timer',
    'train': 'Training',
    'cfop': 'CFOP',
    'list': 'Listing',
    'stats': 'Stats',
    'graph': 'Graph',
    'detail': 'Detail',
    'doctor': 'Doctor',
    'index': 'Index',
    'reset': 'Reset',
    'edit': 'Edition',
    'delete': 'Delete',
    'scramble': 'Scrambles',
}


def main() -> int:
    """
    Run term-timer CLI application.

    Returns:
        Exit code (0 for success).

    """
    with piped():
        return start()


def start() -> int:
    """
    Read the command line, and run the command it asks for.

    Returns:
        Exit code (0 for success).

    """
    configure_logging()
    install_panic(LOGGING_PATH)

    options = get_arguments()
    command = COMMAND_RESOLUTIONS.get(options.command, options.command)

    if command not in {'merge', 'import'}:
        SCREEN.title(f'{ command.title() } - Term-Timer')

    if (
            command in BANNER_MODES
            and DISPLAY_BANNER
            and SCREEN.drawing
            and not os.getenv('BOTTLE_CHILD')
    ):
        show_banner(BANNER_MODES[command])

    if unknown := current_theme().notice:
        SCREEN.present(*notice('caution', unknown), aside=True)

    try:
        return run_command(command, options)
    except KeyboardInterrupt:
        return 0


def run_command(  # ruff: ignore[complex-structure, too-many-branches, too-many-return-statements]
        command: str, options: Namespace,
) -> int:
    """
    Run the resolved command.

    Args:
        command: The resolved command name.
        options: The parsed command options.

    Returns:
        Exit code (0 for success).

    """
    if command == 'ghost':
        return asyncio.run(ghost(options), debug=ASYNCIO_DEBUG)
    if command == 'daily':
        return asyncio.run(daily(options), debug=ASYNCIO_DEBUG)
    if command == 'solve':
        return asyncio.run(timer(options), debug=ASYNCIO_DEBUG)
    if command == 'train':
        return asyncio.run(trainer(options), debug=ASYNCIO_DEBUG)
    if command == 'drill':
        return asyncio.run(driller(options), debug=ASYNCIO_DEBUG)
    if command == 'routine':
        return asyncio.run(routine(options), debug=ASYNCIO_DEBUG)
    if command == 'reset':
        return asyncio.run(reset(options), debug=ASYNCIO_DEBUG)
    if command == 'battle':
        # Its cryptography is of no use to the others
        from term_timer.scripts.commands.battle import battle  # ruff: ignore[import-outside-top-level]

        return asyncio.run(battle(options), debug=ASYNCIO_DEBUG)
    # Textual and the web server weigh a third of the imports of this
    # module: only the commands opening them pay for their loading
    if command == 'browse':
        from term_timer.browse.app import run_browse  # ruff: ignore[import-outside-top-level]

        asyncio.run(run_browse(), debug=ASYNCIO_DEBUG)
        return 0
    if command == 'config':
        from term_timer.config_edit.app import run_config_edit  # ruff: ignore[import-outside-top-level]

        asyncio.run(run_config_edit(), debug=ASYNCIO_DEBUG)
        return 0
    if command == 'daemon':
        from term_timer.scripts.commands.daemon import daemon  # ruff: ignore[import-outside-top-level]

        return daemon(options)
    if command == 'serve':
        from term_timer.server.app import Server  # ruff: ignore[import-outside-top-level]

        Server().run_server(options.host, options.port, debug=DEBUG)
        return 0
    if command in {'edit', 'delete', 'import', 'merge', 'scramble'}:
        return manage(command, options)
    return asyncio.run(tools(command, options), debug=ASYNCIO_DEBUG)
