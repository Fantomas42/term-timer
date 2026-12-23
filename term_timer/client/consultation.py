"""
Questions asked to the daemon by the commands that only show.

The daemon reads the files and computes; what comes back is data, drawn
by the command. A daemon that is not there is started.
"""
import asyncio
import logging
from collections.abc import Awaitable
from collections.abc import Callable
from types import TracebackType
from typing import TYPE_CHECKING
from typing import Any
from typing import Final
from typing import Self

from term_timer.client.connection import DaemonClient
from term_timer.client.connection import DaemonGoneError
from term_timer.client.connection import DaemonUnreachableError
from term_timer.client.launcher import DaemonLauncher
from term_timer.client.launcher import LaunchError
from term_timer.interface.console import console
from term_timer.protocol.frames import ProtocolError

if TYPE_CHECKING:
    from rich.console import Console

logger = logging.getLogger(__name__)

STOPPING: Final = 'daemon.stopping'


HISTORY_PAGE: Final = 1000

# Readings of files that change in between
ATTEMPTS: Final = 5


class ConsultationError(Exception):
    """
    The daemon gives no answer, for a reason to be told.

    Attributes:
        code: The one of the daemon, empty when it did not answer.

    """

    code = ''


async def stored_solves(
        ask: Callable[..., Awaitable[dict[str, Any]]],
        **which: Any,  # ruff: ignore[any-type]
) -> list[Any]:
    """
    Read a whole session, page after page.

    Args:
        ask: How to ask something to the daemon.
        which: The session.

    Returns:
        The solves as they are stored, oldest first.

    """
    stored: list[Any] = []
    total = 1

    while len(stored) < total:
        page = await ask(
            'solves.list', **which, offset=len(stored), limit=HISTORY_PAGE,
        )
        total = page['total']
        stored += page['solves']
        if not page['solves']:
            break

    return stored


async def converted_solves(
        ask: Callable[..., Awaitable[dict[str, Any]]],
        command: str,
        **args: Any,  # ruff: ignore[any-type]
) -> tuple[dict[str, Any], list[Any]]:
    """
    Read solves converted by the daemon, page after page.

    Args:
        ask: How to ask something to the daemon.
        command: Name of the question.
        args: Its arguments.

    Returns:
        The first answer, and all the solves.

    Raises:
        ConsultationError: The files never stay the same.

    """
    for _ in range(ATTEMPTS):
        answer = await ask(command, offset=0, **args)
        solves: list[Any] = answer['solves']
        while len(solves) < answer['total']:
            following = await ask(command, offset=len(solves), **args)
            if following['digest'] != answer['digest']:
                break
            solves += following['solves']
        else:
            return answer, solves

    msg = 'The files change while they are read'
    raise ConsultationError(msg)


class Consultation:
    """A few questions to the daemon, then goodbye."""

    def __init__(self, name: str,
                 launcher: DaemonLauncher | None = None,
                 notices: 'Console' = console) -> None:
        """
        Prepare to ask.

        Args:
            name: What is asking, for the others.
            launcher: What starts the daemon.
            notices: Where to say that the daemon is outdated.

        """
        self.notices = notices
        self.name = name
        self.launcher = launcher or DaemonLauncher()
        self.daemon = DaemonClient(name, home=self.launcher.home)
        self.reaching = asyncio.Lock()
        self.dismissed = False

    async def reach(self) -> None:
        """
        Find the daemon, or start it.

        Raises:
            ConsultationError: There is none.

        """
        daemon = DaemonClient(
            self.name, (STOPPING,), home=self.launcher.home,
        )
        try:
            await self.launcher.connect(daemon)
        except (LaunchError, DaemonUnreachableError) as error:
            raise ConsultationError(str(error)) from error

        self.daemon = daemon

    async def ask(
            self, command: str, *, again: bool = False,
            **args: Any,  # ruff: ignore[any-type]
    ) -> dict[str, Any]:
        """
        Ask something, once more when the daemon died meanwhile.

        Args:
            command: Name of the question.
            again: Whether the daemon died already.
            args: Its arguments.

        Returns:
            The answer.

        Raises:
            ConsultationError: There is none.

        """
        daemon = self.daemon
        try:
            return await daemon.request(command, **args)
        except ProtocolError as error:
            refusal = ConsultationError(str(error))
            refusal.code = error.code
            raise refusal from error
        except DaemonGoneError as error:
            logger.warning('No answer to %s: %s', command, error)
            if again:
                raise ConsultationError(str(error)) from error

        async with self.reaching:
            self.dismissed = self.dismissed or self.said_goodbye(daemon)
            if self.dismissed:
                msg = 'The daemon was stopped'
                raise ConsultationError(msg)
            # Several questions may be waiting: the first one reconnects
            if self.daemon is daemon:
                await self.reach()

        return await self.ask(command, again=True, **args)

    @staticmethod
    def said_goodbye(daemon: DaemonClient) -> bool:
        """
        Tell whether a daemon left for good, someone asking it to.

        Args:
            daemon: The connection it was on.

        Returns:
            True when nobody is to start it again.

        """
        while not daemon.events.empty():
            event = daemon.events.get_nowait()
            if event is not None and event['topic'] == STOPPING:
                return not event['data']['restart']

        return False

    async def __aenter__(self) -> Self:
        """
        Find the daemon.

        Returns:
            The consultation, open.

        """
        await self.reach()
        if self.daemon.outdated:
            self.notices.print(
                '😴 The daemon runs an older code: '
                '[b]term-timer daemon restart[/b]',
                style='caution',
            )

        return self

    async def __aexit__(
            self,
            kind: type[BaseException] | None,
            error: BaseException | None,
            trace: TracebackType | None,
    ) -> None:
        """Leave."""
        await self.daemon.close()
