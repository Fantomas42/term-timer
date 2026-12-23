"""
Process of the daemon, in the foreground.

Started by systemd or by a client, never by hand: the commands are the
ones of ``term-timer daemon``.
"""
import asyncio
import logging
import signal
import sys
import time
from typing import Final

from term_timer.config import ASYNCIO_DEBUG
from term_timer.daemon.logs import DaemonLog
from term_timer.daemon.server import Daemon
from term_timer.daemon.settings import InvalidConfigError
from term_timer.daemon.settings import SettingsReader
from term_timer.logger import spawn
from term_timer.protocol.discovery import DaemonLock

logger = logging.getLogger('term_timer.daemon')

# Seconds between two looks at the date
HOUSEKEEPING_DELAY: Final = 30

# Known by the systemd unit, for it not to insist
ALREADY_RUNNING: Final = 3

BAD_CONFIG: Final = 4

LOCK_ATTEMPTS: Final = 10

LOCK_DELAY: Final = 0.03


async def keep_house(log: DaemonLog) -> None:
    """
    Follow the date, for the panic keys to write in the right file.

    Args:
        log: The log of the daemon.

    """
    while 42:
        await asyncio.sleep(HOUSEKEEPING_DELAY)
        if log.roll():
            logger.info('A new day')


async def serve(settings: SettingsReader, log: DaemonLog) -> None:
    """
    Serve until a signal or a command stops the daemon.

    Args:
        settings: The configuration.
        log: The log of the daemon.

    """
    daemon = Daemon(settings)
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, daemon.ask_to_stop)

    keeper = spawn(keep_house(log), 'housekeeping')
    try:
        await daemon.run()
    finally:
        keeper.cancel()


def take(lock: DaemonLock) -> bool:
    """
    Take the directory, insisting a little.

    A client looking whether the lock is free holds it for an instant,
    and must not pass for a daemon.

    Args:
        lock: The lock of the directory.

    Returns:
        False when a daemon is there.

    """
    for _ in range(LOCK_ATTEMPTS):
        if lock.acquire():
            return True
        time.sleep(LOCK_DELAY)

    return False


def main() -> int:
    """
    Run the daemon.

    Returns:
        The exit code.

    """
    lock = DaemonLock()
    if not take(lock):
        print('A daemon is running already', file=sys.stderr)  # ruff: ignore[print]
        return ALREADY_RUNNING

    try:
        settings = SettingsReader()
    except InvalidConfigError as error:
        print(error, file=sys.stderr)  # ruff: ignore[print]
        return BAD_CONFIG

    log = DaemonLog()
    log.start()
    try:
        asyncio.run(serve(settings, log), debug=ASYNCIO_DEBUG)
    except Exception:
        logger.exception('The daemon crashed')
        raise
    finally:
        log.stop()
        lock.release()

    return 0


if __name__ == '__main__':
    sys.exit(main())
