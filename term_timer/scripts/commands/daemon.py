"""Daemon command: start it, stop it, know how it is."""
import asyncio
import time
from argparse import Namespace
from typing import Any
from typing import Final

from term_timer.client.connection import DaemonClient
from term_timer.client.connection import DaemonGoneError
from term_timer.client.connection import DaemonUnreachableError
from term_timer.client.launcher import DaemonLauncher
from term_timer.client.launcher import LaunchError
from term_timer.interface.console import console
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import ProtocolError

# The code systemctl gives to a service that is not running
NOT_RUNNING: Final = 3


def print_status(
        status: dict[str, Any], *, managed: bool, outdated: bool,
) -> None:
    """
    Print how the daemon is.

    Args:
        status: What it says of itself.
        managed: Whether systemd runs it.
        outdated: Whether it runs another code than this command.

    """
    minutes = int((time.time() - status['started']) // 60)
    days, hours = minutes // 1440, minutes // 60 % 24
    age = f'{ days }d { hours }h { minutes % 60 }m'

    console.print(
        f'🟢 Daemon running for { age }, pid { status["pid"] },',
        f'version { status["version"] } ({ status["build"] }),',
        'run by systemd' if managed else 'started by a client',
        highlight=False,
    )
    for session in status['sessions']:
        console.print(
            f'   Session { session["name"] } ({ session["kind"] }):',
            session['state'], highlight=False, markup=False,
        )
    for client in status['clients']:
        console.print(
            f'   Client { client["cid"] }: { client["name"] }',
            highlight=False, markup=False,
        )
    if outdated:
        console.print(
            '😴 It runs an older code: term-timer daemon restart',
            style='warning',
        )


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
        console.print('⚪ No daemon is running.')
        return NOT_RUNNING

    status = await client.request('daemon.status')
    outdated = client.outdated
    await client.close()

    status['clients'] = [
        other for other in status['clients'] if other['cid'] != client.cid
    ]
    print_status(status, managed=launcher.managed, outdated=outdated)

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
            console.print('🟢 Daemon started.')
        else:
            console.print('🟢 The daemon is running already.')
    elif action == 'stop':
        if await launcher.stop(force=force):
            console.print('⚪ Daemon stopped.')
        else:
            console.print('⚪ No daemon is running.')
    elif await launcher.restart(force=force):
        console.print('🟢 Daemon restarted.')
    else:
        console.print('🟢 No daemon was running, started one.')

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
