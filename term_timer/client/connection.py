"""A connection to a server, the daemon above all."""
import asyncio
import itertools
import time
from pathlib import Path
from types import TracebackType
from typing import Any
from typing import ClassVar
from typing import Final
from typing import Self
from typing import override

from websockets.asyncio.client import ClientConnection
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed
from websockets.exceptions import WebSocketException

from term_timer import __version__
from term_timer.constants import TT_DIRECTORY
from term_timer.logger import spawn
from term_timer.protocol.build import fingerprint
from term_timer.protocol.discovery import DaemonAddress
from term_timer.protocol.discovery import read_address
from term_timer.protocol.frames import MAX_FRAME
from term_timer.protocol.frames import VERSION
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.frames import decode
from term_timer.protocol.frames import encode

# The daemon is on this machine: past this delay it is stuck
WELCOME_DELAY: Final = 5.0


class UnreachableError(Exception):
    """Nobody answers, or not who was looked for."""


class DaemonUnreachableError(UnreachableError):
    """Nobody answers behind the address of the daemon."""


class GoneError(Exception):
    """The connection closed, by the server or by an accident."""


class DaemonGoneError(GoneError):
    """The connection to the daemon closed."""


class ServerClient:
    """
    Conversation with a server of the protocol.

    Requests are awaited, events are read from a queue. Both come in the
    order of the server: the events published before an answer are in
    the queue when the answer arrives.

    Attributes:
        gone_error: What is raised by anything asked, told or waited for
            once the connection is closed.

    """

    gone_error: ClassVar[type[GoneError]] = GoneError

    def __init__(self, name: str, topics: tuple[str, ...] = ()) -> None:
        """
        Prepare a connection, not open yet.

        Args:
            name: What the client is, for the others.
            topics: Prefixes of the topics it follows.

        """
        self.name = name
        self.topics = topics

        self.connection: ClientConnection | None = None
        self.reader: asyncio.Task[None] | None = None
        self.welcome: dict[str, Any] = {}
        # Ends with None once the connection is over
        self.events: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.refusals: list[dict[str, Any]] = []
        self.numbers = itertools.count(1)
        self.waiting: dict[int, asyncio.Future[dict[str, Any]]] = {}

    @property
    def cid(self) -> str:
        """Identifier given by the server."""
        return str(self.welcome.get('cid', ''))

    @property
    def outdated(self) -> bool:
        """Tell whether the server runs another code than this one."""
        server = self.welcome.get('server', {})

        return bool(server.get('build') != fingerprint())

    @property
    def hello(self) -> dict[str, Any]:
        """First frame of the connection, as every server expects it."""
        return {
            'type': 'hello',
            'v': VERSION,
            'client': {
                'name': self.name,
                'version': __version__,
                'build': fingerprint(),
            },
            'topics': list(self.topics),
        }

    async def read(self) -> None:
        """Sort what the server sends, until it stops."""
        connection = self.opened
        try:
            async for text in connection:
                await self.take(decode(text))
        except ConnectionClosed:
            pass
        finally:
            for future in self.waiting.values():
                if not future.done():
                    future.set_exception(self.gone_error(
                        f'Connection closed: { connection.close_code }',
                    ))
            self.waiting.clear()
            self.events.put_nowait(None)

    async def take(self, frame: dict[str, Any]) -> None:
        """
        Take a frame, before the next one is read.

        Args:
            frame: What the server sent.

        """
        self.sort(frame)

    def sort(self, frame: dict[str, Any]) -> None:
        """
        Put a frame where it is waited for.

        Args:
            frame: An event, or an answer.

        """
        if frame.get('type') == 'event':
            self.events.put_nowait(frame)
            return

        future = self.waiting.pop(frame.get('id') or 0, None)
        if future is None:
            # An input refused, nobody waits for its answer
            self.refusals.append(frame)
        elif not future.done():
            future.set_result(frame)

    @property
    def opened(self) -> ClientConnection:
        """Connection, once open."""
        if self.connection is None:
            msg = 'Not connected'
            raise self.gone_error(msg)

        return self.connection

    async def request(self, command: str, **args: Any) -> dict[str, Any]:  # ruff: ignore[any-type]
        """
        Ask the server for something.

        Args:
            command: Name of the command.
            args: Its arguments.

        Returns:
            The answer.

        Raises:
            ProtocolError: The server refuses.

        """
        number = next(self.numbers)
        future: asyncio.Future[dict[str, Any]] = (
            asyncio.get_running_loop().create_future()
        )
        if self.reader is None or self.reader.done():
            msg = 'Not connected'
            raise self.gone_error(msg)

        self.waiting[number] = future
        try:
            await self.opened.send(encode({
                'type': 'request', 'id': number,
                'command': command, 'args': args,
            }))
        except ConnectionClosed as error:
            self.waiting.pop(number, None)
            msg = 'Connection closed'
            raise self.gone_error(msg) from error

        frame = await future
        if 'error' in frame:
            refusal = frame['error']
            raise ProtocolError(
                refusal.get('code', ''), refusal.get('message', ''),
                refusal.get('state', ''),
            )

        ok: dict[str, Any] = frame.get('ok', {})

        return ok

    async def send(self, topic: str, **data: Any) -> None:  # ruff: ignore[any-type]
        """
        Tell the server what is seen of a cube.

        Args:
            topic: What it is.
            data: What there is to say of it.

        """
        try:
            await self.opened.send(encode(
                {'type': 'input', 'topic': topic, 'data': data},
            ))
        except ConnectionClosed as error:
            msg = 'Connection closed'
            raise self.gone_error(msg) from error

    async def wait_for(
            self, topic: str, **expected: Any,  # ruff: ignore[any-type]
    ) -> dict[str, Any]:
        """
        Read the events up to one of them.

        Args:
            topic: Its topic.
            expected: Values its data must have.

        Returns:
            Its data.

        """
        while (event := await self.events.get()) is not None:
            data: dict[str, Any] = event['data']
            if event['topic'] == topic and all(
                    data.get(name) == value
                    for name, value in expected.items()
            ):
                return data

        msg = f'Connection closed: { self.opened.close_code }'
        raise self.gone_error(msg)

    @staticmethod
    def clock() -> int:
        """
        Date something seen now.

        Returns:
            The clock of this client, in nanoseconds.

        """
        return time.monotonic_ns()

    async def close(self) -> None:
        """Leave, properly."""
        if self.connection is not None:
            await self.connection.close()
        if self.reader is not None:
            await self.reader

    async def open(self) -> dict[str, Any]:
        """Connect to the server."""
        raise NotImplementedError

    async def __aenter__(self) -> Self:
        """
        Connect.

        Returns:
            The client, connected.

        """
        await self.open()

        return self

    async def __aexit__(
            self,
            kind: type[BaseException] | None,
            error: BaseException | None,
            trace: TracebackType | None,
    ) -> None:
        """Leave."""
        await self.close()


class DaemonClient(ServerClient):
    """Conversation with the daemon."""

    gone_error = DaemonGoneError

    def __init__(
            self,
            name: str,
            topics: tuple[str, ...] = (),
            address: DaemonAddress | None = None,
            home: Path = TT_DIRECTORY,
    ) -> None:
        """
        Prepare a connection, not open yet.

        Args:
            name: What the client is, for the others.
            topics: Prefixes of the topics it follows.
            address: Where the daemon is, None to look for it.
            home: Where to look for it.

        """
        super().__init__(name, topics)

        self.address = address
        self.home = home

    @override
    async def open(self) -> dict[str, Any]:
        """
        Connect to the daemon.

        Returns:
            The welcome, with the sessions under way.

        Raises:
            DaemonUnreachableError: Nobody answers, or not as a daemon.

        """
        address = self.address or read_address(self.home)
        if address is None:
            msg = 'No daemon is running'
            raise DaemonUnreachableError(msg)

        try:
            async with asyncio.timeout(WELCOME_DELAY):
                self.connection = await connect(
                    address.url,
                    compression=None,
                    max_size=MAX_FRAME,
                    # Never a proxy between a machine and itself
                    proxy=None,
                )
                await self.connection.send(
                    encode({**self.hello, 'token': address.token}),
                )
                self.welcome = decode(await self.connection.recv())
        except (
                OSError, TimeoutError, WebSocketException, ProtocolError,
        ) as error:
            if self.connection is not None:
                await self.connection.close()
            msg = f'No daemon answers on port { address.port }: { error }'
            raise DaemonUnreachableError(msg) from error

        self.reader = spawn(self.read(), f'read-{ self.cid }')

        return self.welcome
