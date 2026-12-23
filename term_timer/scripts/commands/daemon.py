"""Daemon command: start it, stop it, know how it is."""
import asyncio
import time
from argparse import Namespace
from functools import partial
from typing import Final

from term_timer.client.connection import DaemonClient
from term_timer.client.connection import DaemonGoneError
from term_timer.client.connection import DaemonUnreachableError
from term_timer.client.launcher import DaemonLauncher
from term_timer.client.launcher import LaunchError
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.daemon import DaemonView
from term_timer.interface.screens.daemon import draw_daemon
from term_timer.interface.screens.daemon import plain_daemon
from term_timer.interface.screens.notice import notice
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import ProtocolError

# The code systemctl gives to a service that is not running
NOT_RUNNING: Final = 3


async def show_status(launcher: DaemonLauncher) -> int:
    """
    Tell how the daemon is.

    Args:
        launcher: The daemon.

    Returns:
        The exit code, 3 when it is not running.

    """
    client = DaemonClient('term-timer daemon', home=launcher.home)
    try:
        await client.open()
    except DaemonUnreachableError:
        SCREEN.present(*notice('none', 'No daemon is running.'))
        return NOT_RUNNING

    status = await client.request('daemon.status')
    outdated = client.outdated
    await client.close()

    status['clients'] = [
        other for other in status['clients'] if other['cid'] != client.cid
    ]
    view = DaemonView(
        status, managed=launcher.managed, outdated=outdated, now=time.time(),
    )
    SCREEN.present(partial(draw_daemon, view), partial(plain_daemon, view))

    return 0


async def reload(launcher: DaemonLauncher) -> int:
    """
    Make the daemon read its configuration again.

    Args:
        launcher: The daemon.

    Returns:
        The exit code.

    """
    async with DaemonClient(
            'term-timer daemon', home=launcher.home,
    ) as client:
        changed = (await client.request('daemon.reload'))['changed']

    SCREEN.present(*notice(
        'good',
        f'Changed: { ", ".join(changed) }.' if changed
        else 'Nothing changed.',
    ))

    return 0


async def run_action(
        action: str, launcher: DaemonLauncher, *, force: bool,
) -> int:
    """
    Do what is asked.

    Args:
        action: What to do.
        launcher: The daemon.
        force: Whether to end the sessions under way.

    Returns:
        The exit code.

    """
    if action == 'status':
        return await show_status(launcher)
    if action == 'reload':
        return await reload(launcher)

    if action == 'start':
        if await launcher.start():
            message = 'Daemon started.'
        else:
            message = 'The daemon is running already.'
    elif action == 'stop':
        if await launcher.stop(force=force):
            message = 'Daemon stopped.'
        else:
            message = 'No daemon is running.'
    elif await launcher.restart(force=force):
        message = 'Daemon restarted.'
    else:
        message = 'No daemon was running, started one.'

    SCREEN.present(*notice('none' if action == 'stop' else 'good', message))

    return 0


def daemon(
        options: Namespace, launcher: DaemonLauncher | None = None,
) -> int:
    """
    Run an action on the daemon.

    Args:
        options: The command line.
        launcher: The daemon, the one of the user by default.

    Returns:
        The exit code.

    """
    launcher = launcher or DaemonLauncher()

    try:
        return asyncio.run(
            run_action(options.action, launcher, force=options.force),
        )
    except ProtocolError as error:
        hint = (
            ', --force ends them' if error.code == ErrorCode.BUSY else ''
        )
        SCREEN.present(*notice('bad', f'{ error }{ hint }.'))
    except (LaunchError, DaemonUnreachableError, DaemonGoneError) as error:
        SCREEN.present(*notice('bad', f'{ error }.'))

    return 1
