"""
Changes of solves already written, asked to the daemon.

The commands ``edit`` and ``delete`` and the pages of the web server
come here: none of them writes a file. Each change is a conversation of
its own, over before this returns: a question asked to the user in
between may wait for hours.

A change is asked once. When the daemon dies before it answers, nobody
knows whether it is done, and deleting again might delete another solve:
that is told, and left to the user.
"""
import asyncio
import logging
from http import HTTPStatus
from typing import Any
from typing import Final

from term_timer.client.connection import DaemonClient
from term_timer.client.connection import DaemonGoneError
from term_timer.client.connection import DaemonUnreachableError
from term_timer.client.launcher import DaemonLauncher
from term_timer.client.launcher import LaunchError
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import ProtocolError

logger = logging.getLogger(__name__)

# The daemon writes in milliseconds: past this delay it is stuck
WRITE_DELAY: Final = 15.0

OLDER: Final = (
    'The daemon runs an older code, nothing was written: '
    'term-timer daemon restart'
)

MOVED: Final = (
    'The session changed in the meantime, this solve is not where it '
    'was: nothing was written'
)

UNKNOWN: Final = (
    'The daemon left before answering: look at the session, the change '
    'may be written or not'
)

STATUSES: Final[dict[str, HTTPStatus]] = {
    ErrorCode.NOT_ALLOWED: HTTPStatus.FORBIDDEN,
    ErrorCode.BAD_REQUEST: HTTPStatus.BAD_REQUEST,
}


class WritingError(Exception):
    """
    Nothing was written, or nobody knows, for a reason to be told.

    Attributes:
        status: What it is for a page.

    """

    def __init__(
            self, message: str,
            status: HTTPStatus = HTTPStatus.SERVICE_UNAVAILABLE,
    ) -> None:
        """
        Tell why.

        Args:
            message: The reason, for the user.
            status: What it is for a page.

        """
        super().__init__(message)
        self.status = status


def explain(error: ProtocolError) -> tuple[str, HTTPStatus]:
    """
    Tell the user why the daemon refuses a change.

    Args:
        error: What the daemon says.

    Returns:
        The reason, and what it is for a page.

    """
    if error.code == ErrorCode.UNKNOWN_COMMAND:
        return OLDER, HTTPStatus.SERVICE_UNAVAILABLE
    if error.code in {ErrorCode.CONFLICT, ErrorCode.NOT_FOUND}:
        return MOVED, HTTPStatus.CONFLICT

    return str(error), STATUSES.get(
        error.code, HTTPStatus.SERVICE_UNAVAILABLE,
    )


class SolveWriter:
    """Whoever changes solves, from code that does nothing else."""

    def __init__(
            self, name: str, launcher: DaemonLauncher | None = None,
    ) -> None:
        """
        Prepare to write.

        Args:
            name: What is writing, for the others.
            launcher: What starts the daemon.

        """
        self.name = name
        self.launcher = launcher or DaemonLauncher()

    def write(self, command: str, **args: Any) -> None:  # ruff: ignore[any-type]
        """
        Change a solve, and wait for it to be done.

        Args:
            command: ``solves.edit`` or ``solves.delete``.
            args: Which solve, and what to do of it.

        """
        asyncio.run(self.converse(command, args))

    async def converse(self, command: str, args: dict[str, Any]) -> None:
        """
        Ask for a change on a connection of its own.

        Args:
            command: Name of the command.
            args: Its arguments.

        Raises:
            WritingError: It is refused, or nobody answers.

        """
        daemon = DaemonClient(self.name, home=self.launcher.home)
        try:
            await self.launcher.connect(daemon)
        except (LaunchError, DaemonUnreachableError, OSError) as error:
            msg = f'{ error }: nothing was written'
            raise WritingError(msg) from error

        try:
            async with asyncio.timeout(WRITE_DELAY):
                await daemon.request(command, **args)
        except ProtocolError as error:
            logger.warning('%s refused: %s', command, error)
            raise WritingError(*explain(error)) from error
        except (DaemonGoneError, TimeoutError) as error:
            logger.warning('No answer to %s: %s', command, error)
            raise WritingError(UNKNOWN) from error
        finally:
            await daemon.close()
