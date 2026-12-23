"""Daemon command: start it, stop it, know how it is."""
import asyncio
from argparse import Namespace
from typing import Final

from term_timer.client.connection import DaemonClient
from term_timer.client.connection import DaemonGoneError
from term_timer.client.connection import DaemonUnreachableError
from term_timer.client.launcher import DaemonLauncher
from term_timer.client.launcher import LaunchError
from term_timer.interface.console import console
from term_timer.interface.daemon import DaemonReporter
from term_timer.interface.daemon import daemon_line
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
        console.print(daemon_line('No daemon is running.', running=False))
        return NOT_RUNNING

    status = await client.request('daemon.status')
    outdated = client.outdated
    await client.close()

    status['clients'] = [
        other for other in status['clients'] if other['cid'] != client.cid
    ]
    console.print(DaemonReporter(
        status, managed=launcher.managed, outdated=outdated,
    ).panel)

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

    if changed:
        console.print(f'🔄 Changed: { ", ".join(changed) }.', markup=False)
    else:
        console.print('🔄 Nothing changed.')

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

    console.print(daemon_line(message, running=action != 'stop'))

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
        console.print(f'😱 { error }{ hint }.', style='warning', markup=False)
    except (LaunchError, DaemonUnreachableError, DaemonGoneError) as error:
        console.print(f'😱 { error }.', style='warning', markup=False)

    return 1
