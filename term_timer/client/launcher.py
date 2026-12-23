"""
Start of the daemon by whoever needs it, with systemd or without.

Nobody has to think of the daemon: a client that finds none starts it.
When the unit of ``deploy/install.sh`` is there, systemd does it, and
the daemon is the same whoever asked for it.
"""
import asyncio
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import tempfile
import time
from pathlib import Path
from typing import IO
from typing import Final

from term_timer.client.connection import DaemonClient
from term_timer.client.connection import DaemonUnreachableError
from term_timer.constants import CONFIG_FILE_ENV
from term_timer.constants import TT_DIRECTORY
from term_timer.protocol.discovery import DaemonLock
from term_timer.protocol.discovery import read_address

# Overridden to try a unit without touching the real one
UNIT: Final = os.getenv('TERM_TIMER_UNIT') or 'term-timer.service'

START_DELAY: Final = 15.0

STOP_DELAY: Final = 15.0

POLL_DELAY: Final = 0.02

# Between two demands to systemd
UNIT_DELAY: Final = 0.2


class LaunchError(Exception):
    """The daemon does not start, or does not stop."""


class DaemonLauncher:
    """The one way to start the daemon of a directory."""

    def __init__(
            self,
            home: Path = TT_DIRECTORY,
            unit: str = UNIT,
            start_delay: float = START_DELAY,
            stop_delay: float = STOP_DELAY,
    ) -> None:
        """
        Aim at a daemon, running or not.

        Args:
            home: Its directory.
            unit: Its systemd unit, if it has one.
            start_delay: Seconds left to it to answer.
            stop_delay: Seconds left to it to leave.

        """
        self.home = home.expanduser().absolute()
        self.unit = unit
        self.start_delay = start_delay
        self.stop_delay = stop_delay
        self.lock = DaemonLock(self.home)
        self.tried = False

    @property
    def unit_path(self) -> Path:
        """Where the unit is, once installed."""
        configuration = os.getenv('XDG_CONFIG_HOME')
        root = Path(configuration) if configuration else (
            Path.home() / '.config'
        )

        return root / 'systemd' / 'user' / self.unit

    @property
    def managed(self) -> bool:
        """
        Tell whether systemd runs the daemon of this directory.

        A unit runs the daemon of the directory it was installed for: a
        session on another one starts a daemon of its own.
        """
        try:
            content = self.unit_path.read_text(encoding='utf-8')
        except OSError:
            return False

        return (
            f'Environment="TERM_TIMER_HOME={ self.home }"'
            in content.splitlines()
        )

    @property
    def environment(self) -> dict[str, str]:
        """Environment of the daemon, its paths valid from anywhere."""
        environment = {**os.environ, 'TERM_TIMER_HOME': str(self.home)}
        if CONFIG_FILE_ENV:
            environment['TERM_TIMER_CONFIG'] = str(
                Path(CONFIG_FILE_ENV).expanduser().absolute(),
            )

        return environment

    async def connect(self, client: DaemonClient) -> None:
        """
        Connect a client, starting the daemon when there is none.

        Args:
            client: The client, not connected yet.

        """
        try:
            await client.open()
        except DaemonUnreachableError:
            await self.start()
            await client.open()

    async def answers(self) -> bool:
        """
        Tell whether the daemon is there, and talks.

        Returns:
            True when it welcomed a client.

        """
        client = DaemonClient('launcher', home=self.home)
        try:
            await client.open()
        except DaemonUnreachableError:
            return False

        await client.close()

        return True

    async def start(self) -> bool:
        """
        Start the daemon, and wait for it to answer.

        Several clients may do it at once: the lock lets one daemon in,
        and all of them find it. One about to leave is waited for.

        Returns:
            False when it was running already.

        Raises:
            LaunchError: It does not answer.

        """
        if await self.answers():
            return False

        self.tried = False
        deadline = time.monotonic() + self.start_delay
        process: subprocess.Popen[bytes] | None = None
        managed = self.managed
        asked = 0.0

        with tempfile.TemporaryFile() as output:
            while (now := time.monotonic()) < deadline:
                if not self.lock.free:
                    if await self.answers():
                        self.withdraw(process)
                        return True
                elif managed:
                    # Asked again as long as nobody comes: systemd does
                    # nothing for a unit whose former process is gone and
                    # not yet noticed
                    if now - asked > UNIT_DELAY:
                        await self.start_unit()
                        asked = now
                elif process is None:
                    process = self.spawn(output)
                elif process.poll():
                    msg = f'The daemon failed: { self.tail(output) }'
                    raise LaunchError(msg)

                await asyncio.sleep(POLL_DELAY)

        where = (
            f'journalctl --user -u { self.unit }' if managed
            else self.home / 'logs'
        )
        msg = (
            f'The daemon does not answer after { self.start_delay:.0f}s, '
            f'see { where }'
        )
        raise LaunchError(msg)

    def spawn(self, output: IO[bytes]) -> 'subprocess.Popen[bytes]':
        """
        Start a daemon that outlives this process and its terminal.

        Args:
            output: Where it complains, before it has a log.

        Returns:
            Its process.

        """
        return subprocess.Popen(
            [sys.executable, '-P', '-m', 'term_timer.daemon'],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=output,
            env=self.environment,
            cwd=Path.home(),
            start_new_session=True,
        )

    def withdraw(self, process: 'subprocess.Popen[bytes] | None') -> None:
        """
        Stop the daemon started here, when another one came first.

        Left alone, it would leave by itself on seeing the lock taken.
        Still starting, it would rather take the place of the other one,
        if that one was stopped in the meantime.

        Args:
            process: The process started here, if any.

        """
        address = read_address(self.home)

        if process is not None and (
                address is None or address.pid != process.pid
        ):
            process.terminate()
            process.wait()

    @staticmethod
    def tail(output: IO[bytes]) -> str:
        """
        Read why a daemon failed.

        Args:
            output: Where it complained.

        Returns:
            Its last line.

        """
        output.seek(0)
        lines = output.read().decode(errors='replace').strip().splitlines()

        return lines[-1] if lines else 'no reason given'

    async def start_unit(self) -> None:
        """
        Ask systemd for the daemon.

        Raises:
            LaunchError: It tried, and the daemon does not hold.

        """
        code, _ = await self.systemctl('is-failed')
        if code == 0:
            # A former failure is forgotten, the next one is not
            await self.systemctl('reset-failed')
            if self.tried:
                msg = (
                    'The daemon failed, see '
                    f'journalctl --user -u { self.unit }'
                )
                raise LaunchError(msg)

        self.tried = True
        code, errors = await self.systemctl('start')
        if code:
            msg = f'systemctl start: { errors }'
            raise LaunchError(msg)

    async def systemctl(self, action: str) -> tuple[int, str]:
        """
        Ask systemd for something about the unit.

        Args:
            action: ``start``, ``is-failed``…

        Returns:
            Its exit code, and what it complains about.

        """
        process = await asyncio.create_subprocess_exec(
            'systemctl', '--user', action, self.unit,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, errors = await process.communicate()

        return process.returncode or 0, errors.decode().strip()

    async def stop(
            self, *, force: bool = False, restart: bool = False,
    ) -> bool:
        """
        Stop the daemon, and wait for it to be gone.

        A refusal of the daemon, ``busy`` above all, is let through as
        the ``ProtocolError`` it is.

        Args:
            force: Whether to end the sessions under way.
            restart: Whether another daemon follows, for the clients to
                wait for it.

        Returns:
            False when there was none.

        Raises:
            LaunchError: It is still there after a while.

        """
        client = DaemonClient('launcher', home=self.home)
        try:
            await client.open()
        except DaemonUnreachableError as error:
            if self.lock.free:
                return False
            msg = f'A daemon is there and does not answer: { error }'
            raise LaunchError(msg) from error

        try:
            await client.request(
                'daemon.stop', force=force, restart=restart,
            )
        finally:
            await client.close()

        deadline = time.monotonic() + self.stop_delay
        while not self.lock.free:
            if time.monotonic() > deadline:
                msg = 'The daemon does not leave'
                raise LaunchError(msg)
            await asyncio.sleep(POLL_DELAY)

        return True

    async def restart(self, *, force: bool = False) -> bool:
        """
        Replace the daemon by a new one, running the code of today.

        Args:
            force: Whether to end the sessions under way.

        Returns:
            False when there was none, and one was started.

        """
        former = await self.stop(force=force, restart=True)
        await self.start()

        return former
