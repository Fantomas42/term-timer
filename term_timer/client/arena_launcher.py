"""
Start of an arena by its host, and of the bots coming with it.

Both live on their own: the terminal of the host may close, the battle
goes on without it.
"""
import asyncio
import json
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Final
from typing import NamedTuple

from term_timer.client.launcher import DaemonLauncher
from term_timer.client.launcher import LaunchError
from term_timer.constants import LOGGING_DIRECTORY
from term_timer.protocol.invitation import Invitation

# Its host and its bots are on the machine of the arena, whatever the
# address the others know it by
LOCALHOST: Final = '127.0.0.1'

# Seconds left to an arena to say where it listens, then to leave
START_DELAY: Final = 15.0
STOP_DELAY: Final = 3.0


class ArenaDoor(NamedTuple):
    """
    Where an arena just started is.

    Attributes:
        port: The port it listens on.
        fingerprint: The whole one of its certificate.
        token: What opens its room.

    """

    port: int
    fingerprint: str
    token: str


class ArenaLauncher:
    """The arena of a host, and its bots."""

    def __init__(self, address: str = '') -> None:
        """
        Prepare an arena, not started yet.

        Args:
            address: What the invitation says, found when empty.

        """
        self.address = address
        self.environment = DaemonLauncher().environment
        self.log = LOGGING_DIRECTORY / datetime.now().strftime(  # ruff: ignore[call-datetime-now-without-tzinfo]
            'arena-%Y-%m-%d.log',
        )
        self.process: subprocess.Popen[bytes] | None = None

    def spawn(
            self, *arguments: str, output: int = subprocess.DEVNULL,
    ) -> 'subprocess.Popen[bytes]':
        """
        Start a program that outlives this one and its terminal.

        It complains in a file: a pipe nobody reads any more would end up
        freezing it.

        Args:
            arguments: The module, and what follows its name.
            output: Where its standard output goes.

        Returns:
            Its process.

        """
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with self.log.open('ab') as log:
            return subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
                [sys.executable, '-P', '-m', *arguments],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=log,
                env=self.environment,
                cwd=Path.home(),
                start_new_session=True,
            )

    async def start(self) -> ArenaDoor:
        """
        Start the arena, and wait for it to listen.

        Returns:
            Where it is.

        Raises:
            LaunchError: It does not start.

        """
        self.process = self.spawn(
            'term_timer.arena',
            *(('--address', self.address) if self.address else ()),
            output=subprocess.PIPE,
        )
        output = self.process.stdout
        line = b''
        if output is not None:
            reading = asyncio.create_task(asyncio.to_thread(output.readline))
            try:
                line = await asyncio.wait_for(
                    asyncio.shield(reading), START_DELAY,
                )
            except TimeoutError:
                # Its end is what lets the thread go
                self.process.kill()
                await reading
            output.close()

        try:
            return ArenaDoor(**json.loads(line))
        except (TypeError, ValueError) as error:
            msg = f'The arena does not start, see { self.log }'
            raise LaunchError(msg) from error

    def invite(self, invitation: Invitation, times: list[float]) -> None:
        """
        Start bots, which go to the room by themselves.

        Args:
            invitation: The room.
            times: Seconds each one takes to solve.

        """
        link = invitation._replace(address=LOCALHOST).link
        for rank, time in enumerate(times):
            twins = times[:rank].count(time)
            self.spawn(
                'term_timer.arena.bot', link, '--time', str(time),
                '--name', f'Bot { time:g}' + (
                    f' #{ twins + 1 }' if twins else ''
                ),
            )

    async def stop(self) -> None:
        """Stop the arena, nobody being left to play in it."""
        if self.process is None or self.process.poll() is not None:
            return

        self.process.terminate()
        with suppress(subprocess.TimeoutExpired):
            await asyncio.to_thread(self.process.wait, STOP_DELAY)
