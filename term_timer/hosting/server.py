"""What every server of the protocol does: its door and its sessions."""
import asyncio
import logging
import ssl
import time
from collections.abc import Awaitable
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any
from typing import ClassVar
from typing import Final

from websockets.asyncio.server import Server
from websockets.asyncio.server import ServerConnection
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request
from websockets.http11 import Response

from term_timer import __version__
from term_timer.engine.events import END_TOPIC
from term_timer.engine.events import RESULT_TOPIC
from term_timer.engine.events import End
from term_timer.hosting.clients import QUEUE_SIZE
from term_timer.hosting.clients import Client
from term_timer.hosting.session import PILOT_DELAY
from term_timer.hosting.session import HostedSession
from term_timer.hosting.session import Party
from term_timer.protocol.build import fingerprint
from term_timer.protocol.frames import CUBE_TOPICS
from term_timer.protocol.frames import MAX_FRAME
from term_timer.protocol.frames import MERGED_TOPICS
from term_timer.protocol.frames import VERSION
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import CloseCode
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.frames import decode
from term_timer.protocol.frames import encode

logger = logging.getLogger(__name__)

# A connection saying nothing holds a place for nobody
HELLO_DELAY: Final = 10.0

PING_DELAY: Final = 10.0

# What a client gets to read its last frames when the server stops
FLUSH_DELAY: Final = 2.0

Handler = Callable[[Client, Fields], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ServerOptions:
    """
    How patient a server is.

    Attributes:
        pilot_delay: Seconds a session waits for a pilot.
        hello_delay: Seconds a connection has to say who it is.
        queue_size: Frames a client may be late by.

    """

    pilot_delay: float = PILOT_DELAY
    hello_delay: float = HELLO_DELAY
    queue_size: int = QUEUE_SIZE


class SessionServer:  # ruff: ignore[too-many-public-methods]
    """
    Server of the protocol, whoever its clients are.

    It reads the frames, answers them and tells the events. Whom it
    trusts, which sessions it opens and what else it can be asked are
    left to the server built on it.

    Attributes:
        role: What it calls itself, in the welcome and in its events.

    """

    role: ClassVar[str]

    def __init__(self, options: ServerOptions) -> None:
        """
        Prepare a server, not listening yet.

        Args:
            options: How patient it is.

        """
        self.options = options
        self.build = fingerprint()
        self.server: Server | None = None

        self.clients: dict[str, Client] = {}
        self.sessions: dict[str, HostedSession] = {}
        self.connections = 0
        self.sequence = 0

        self.stopping = asyncio.Event()

        self.commands: dict[str, Handler] = {
            'session.pilot': self.pilot_session,
            'session.release': self.release_session,
            'session.close': self.close_session,
            'source.attach': self.attach_source,
            'source.detach': self.detach_source,
            'attempt.scrambled': self.scrambled,
            'attempt.skip': self.skip,
            'attempt.start': self.start_attempt,
            'attempt.stop': self.stop_attempt,
            'attempt.settle': self.settle_attempt,
        }

    # Life of the server

    async def listen(
            self,
            host: str,
            port: int = 0,
            secrecy: ssl.SSLContext | None = None,
    ) -> None:
        """
        Open the door.

        Args:
            host: The address to listen on.
            port: The port, 0 for the system to choose one.
            secrecy: What the frames are encrypted with, None in clear.

        """
        self.server = await serve(
            self.welcome, host, port,
            ssl=secrecy,
            process_request=self.check_origin,
            # A frame is not worth the time spent compressing it
            compression=None,
            max_size=MAX_FRAME,
            ping_interval=PING_DELAY,
            ping_timeout=PING_DELAY,
            close_timeout=FLUSH_DELAY,
            server_header=None,
        )

    @property
    def port(self) -> int:
        """Port given by the system."""
        if self.server is None:
            return 0

        return int(next(iter(self.server.sockets)).getsockname()[1])

    def close_door(self) -> None:
        """Let nobody else in, the clients already there staying."""
        self.stopping.set()
        if self.server is not None:
            self.server.close(close_connections=False)

    async def see_off(self) -> None:
        """
        End the sessions, then let the clients go.

        What the sessions keep is written, and the clients read all of
        it before their connection closes.
        """
        for client in self.clients.values():
            client.give_up()
        for session in list(self.sessions.values()):
            await session.shut(End.STOPPED)

        clients = list(self.clients.values())
        await asyncio.gather(
            *(client.flush(FLUSH_DELAY) for client in clients),
        )
        for client in clients:
            client.dismiss(CloseCode.STOPPING)
        await asyncio.gather(
            *(client.closing for client in clients if client.closing),
        )
        if self.server is not None:
            try:
                async with asyncio.timeout(FLUSH_DELAY):
                    await self.server.wait_closed()
            except TimeoutError:
                # Someone at the door, who never said a word
                logger.info('A connection was still opening')

    # The door

    @property
    def origins(self) -> frozenset[str]:
        """The web pages let in, none unless a server says so."""
        return frozenset()

    def trusts(self, hello: Fields) -> bool:
        """Tell whether a first frame proves what it has to."""
        raise NotImplementedError

    async def check_origin(
            self, connection: ServerConnection, request: Request,
    ) -> Response | None:
        """
        Refuse the web pages, except the ones of ``origins``.

        Any page open in a browser may try this address, and a browser
        always says which page it speaks for.

        Args:
            connection: The connection opening.
            request: What it asks for.

        Returns:
            The refusal, None to go on.

        """
        origins = request.headers.get_all('Origin')

        if all(origin in self.origins for origin in origins):
            return None

        logger.warning('Refused a page of %s', origins)

        return connection.respond(HTTPStatus.FORBIDDEN, 'Forbidden\n')

    async def greet(self, connection: ServerConnection) -> Client | None:
        """
        Read the first frame of a connection.

        Args:
            connection: The connection.

        Returns:
            The client, None when the connection is refused.

        """
        code = CloseCode.BAD_HELLO
        try:
            hello = await self.read_hello(connection)
            refusal = (
                self.refuse(hello)
                or await self.examine(connection, hello)
                # The server may have stopped during the examination
                or self.refuse(hello)
            )
            if refusal is None:
                return self.admit(connection, hello)
            code, reason = refusal
        except TimeoutError:
            reason = 'silent'
        except BadRequestError as error:
            reason = str(error)

        logger.warning('Connection refused: %s', reason)
        await connection.close(code, reason[:100])

        return None

    async def read_hello(self, connection: ServerConnection) -> Fields:
        """
        Wait for the first frame of a connection.

        Args:
            connection: The connection.

        Returns:
            The fields of the frame.

        """
        async with asyncio.timeout(self.options.hello_delay):
            return Fields(decode(await connection.recv()))

    def refuse(self, hello: Fields) -> tuple[CloseCode, str] | None:
        """
        Say why a first frame does not open the door.

        Args:
            hello: The first frame.

        Returns:
            The code and the reason of the refusal, None to let in.

        """
        if hello.data.get('type') != 'hello':
            return CloseCode.BAD_HELLO, 'no hello'

        if hello.data.get('v') != VERSION:
            return CloseCode.BAD_VERSION, 'another version'

        if not self.trusts(hello):
            return CloseCode.REFUSED, 'wrong token'

        if self.stopping.is_set():
            return CloseCode.STOPPING, 'stopping'

        return None

    async def examine(  # ruff: ignore[unused-self]
            self,
            connection: ServerConnection,  # ruff: ignore[unused-method-parameter]
            hello: Fields,  # ruff: ignore[unused-method-parameter]
    ) -> tuple[CloseCode, str] | None:
        """
        Ask for more than a first frame, nothing by default.

        Args:
            connection: The connection.
            hello: Its first frame.

        Returns:
            The code and the reason of the refusal, None to let in.

        """
        return None

    def admit(self, connection: ServerConnection, hello: Fields) -> Client:
        """
        Let a client in.

        Args:
            connection: Its connection.
            hello: Its first frame.

        Returns:
            The client.

        """
        about = Fields(hello.data.get('client'), 'client')
        name = about.text('name', '')
        # Only shown: a strange one is no reason to refuse the client
        version = str(about.data.get('version') or '')
        topics = tuple(hello.texts('topics'))
        self.connections += 1

        return Client(
            connection,
            Party(f'c{ self.connections }', name[:100]),
            topics, self.options.queue_size, version[:100],
        )

    async def welcome(self, connection: ServerConnection) -> None:
        """
        Serve a connection, from its first frame to its last.

        Args:
            connection: The connection.

        """
        try:
            client = await self.greet(connection)
        except ConnectionClosed:
            return
        if client is None:
            return

        cid = client.party.cid
        logger.info('Client %s connected, follows %s', client.party,
                    client.topics)

        # No event can come in between: nothing is awaited from here to
        # the registration
        client.tell(encode({
            'type': 'welcome',
            'v': VERSION,
            'server': {
                'role': self.role,
                'version': __version__,
                'build': self.build,
            },
            'cid': cid,
            'ts': time.time(),
            'seq': self.sequence,
            'sessions': self.shown_sessions,
        }))
        self.clients[cid] = client

        try:
            async for text in connection:
                if client.gone:
                    # Leaving now would close it without saying why
                    continue
                await self.handle(client, text)
        except ConnectionClosed:
            pass
        finally:
            del self.clients[cid]
            client.forget()
            logger.info('Client %s gone, code %s', client.party,
                        connection.close_code)
            await self.miss(client)

    @property
    def shown_sessions(self) -> list[dict[str, Any]]:
        """The sessions a client is told of when it comes."""
        return [session.summary for session in self.sessions.values()]

    async def miss(self, client: Client) -> None:
        """
        Take note of a client that is gone.

        Args:
            client: The client.

        """
        for session in list(self.sessions.values()):
            await session.leave(client.party.cid)

    async def handle(self, client: Client, text: str | bytes) -> None:
        """
        Handle a frame, and answer it.

        Args:
            client: The client sending it.
            text: The frame.

        """
        number: object = None
        try:
            frame = decode(text)
            if frame.get('type') == 'request':
                number = frame.get('id')
            answer = await self.dispatch(client, frame)
        except ProtocolError as error:
            logger.info('Client %s refused: %s', client.party, error)
            client.tell(encode({
                'type': 'response', 'id': number, 'error': error.as_error,
            }))
        else:
            if answer is not None:
                client.tell(encode(
                    {'type': 'response', 'id': number, 'ok': answer},
                ))

    async def dispatch(
            self, client: Client, frame: dict[str, Any],
    ) -> dict[str, Any] | None:
        """
        Give a frame to whoever it is for.

        Args:
            client: The client sending it.
            frame: The frame.

        Returns:
            What answers it, None for what needs no answer.

        Raises:
            BadRequestError: It is neither a request nor an input.

        """
        kind = frame.get('type')

        if kind == 'request':
            return await self.take_request(client, frame)
        if kind == 'input':
            await self.take_input(client, Fields(frame))
            return None

        msg = f'Unexpected frame { str(kind)[:20]!r }'
        raise BadRequestError(msg)

    async def take_request(
            self, client: Client, frame: dict[str, Any],
    ) -> dict[str, Any] | None:
        """
        Take a request.

        Args:
            client: The client asking.
            frame: The frame.

        Returns:
            What answers it, None when the answer comes later.

        """
        return await self.execute(client, Fields(frame))

    async def execute(
            self, client: Client, request: Fields,
    ) -> dict[str, Any]:
        """
        Run a command.

        Args:
            client: The client asking.
            request: The frame.

        Returns:
            What answers it.

        Raises:
            ProtocolError: The command is refused, or failed.

        """
        name = request.text('command')
        handler = self.commands.get(name)
        if handler is None:
            msg = f'Unknown command { name[:40]!r }'
            raise ProtocolError(ErrorCode.UNKNOWN_COMMAND, msg)

        try:
            return await handler(client, Fields(request.data.get('args')))
        except ProtocolError:
            raise
        except Exception as error:
            logger.exception('Bug in %s', name)
            raise ProtocolError(
                ErrorCode.INTERNAL, type(error).__name__,
            ) from error

    async def take_input(self, client: Client, frame: Fields) -> None:
        """
        Take what a client sees of its cube.

        Args:
            client: The client.
            frame: The frame.

        Raises:
            BadRequestError: The topic is not one of a cube.

        """
        topic = frame.text('topic')
        if topic not in CUBE_TOPICS:
            msg = f'Unexpected input { topic[:40]!r }'
            raise BadRequestError(msg)

        session = self.find(client, frame)
        await session.feed(
            client.party.cid, topic, Fields(frame.data.get('data'), 'data'),
        )

    # What happens, told to whoever listens

    def publish(
            self,
            session: HostedSession,
            topic: str,
            data: dict[str, Any],
            origin: str,
    ) -> None:
        """
        Tell an event of a session.

        Args:
            session: The session.
            topic: The topic.
            data: What happened.
            origin: The client it comes from, not told again.

        """
        text = self.envelop(
            topic, data, session.request.kind, session.sid,
        )
        merge = (topic, session.sid) if topic in MERGED_TOPICS else None

        for cid, client in list(self.clients.items()):
            if cid != origin and self.hears(client, session, topic):
                client.tell(text, merge)

        if topic == END_TOPIC:
            self.sessions.pop(session.sid, None)
            if session.abandon is not None:
                session.abandon.cancel()
            logger.info('Session %s ended: %s', session.sid, data)

    def hears(  # ruff: ignore[unused-self]
            self, client: Client, session: HostedSession, topic: str,
    ) -> bool:
        """
        Tell whether an event of a session is for a client.

        Args:
            client: The client.
            session: The session.
            topic: The topic.

        Returns:
            True for its pilot, and for whoever follows the topic.

        """
        return (
            session.pilot is not None
            and session.pilot.cid == client.party.cid
        ) or client.follows(topic)

    def broadcast(self, topic: str, data: dict[str, Any]) -> None:
        """
        Tell an event of the server to every client.

        Args:
            topic: The topic.
            data: What happened.

        """
        text = self.envelop(topic, data, self.role, '')
        for client in list(self.clients.values()):
            client.tell(text)

    def envelop(
            self, topic: str, data: dict[str, Any], source: str, sid: str,
    ) -> str:
        """
        Spell an event.

        Args:
            topic: The topic.
            data: What happened.
            source: Kind of the session, or the server.
            sid: The session, empty for the server.

        Returns:
            The frame, the same for every client.

        """
        self.sequence += 1

        return encode({
            'type': 'event',
            'v': VERSION,
            'seq': self.sequence,
            'ts': time.time(),
            'src': source,
            'sid': sid,
            'topic': topic,
            'data': data,
        })

    # Commands on sessions

    def refuse_to_stay(self) -> None:
        """
        Refuse what would outlive the server.

        Raises:
            ProtocolError: The server stops.

        """
        if self.stopping.is_set():
            msg = f'The { self.role } stops'
            raise ProtocolError(ErrorCode.BUSY, msg)

    def find(self, client: Client, args: Fields) -> HostedSession:
        """
        Find the session a frame is about.

        Args:
            client: The client.
            args: What it says, with the ``sid`` or not.

        Returns:
            The session named, or the only one the client is part of.

        Raises:
            ProtocolError: There is none.
            BadRequestError: There are several.

        """
        sid = args.text('sid', '')
        if sid:
            session = self.sessions.get(sid)
            if session is None:
                msg = f'No session { sid[:20]!r }'
                raise ProtocolError(ErrorCode.UNKNOWN_SESSION, msg)
            return session

        cid = client.party.cid
        own = [
            session for session in self.sessions.values()
            if cid in {
                party.cid for party in (session.pilot, session.source)
                if party is not None
            }
        ]
        if not own:
            msg = 'The client has no part in any session'
            raise ProtocolError(ErrorCode.UNKNOWN_SESSION, msg)
        if len(own) > 1:
            msg = 'The client is part of several sessions, sid is needed'
            raise BadRequestError(msg)

        return own[0]

    def piloted(self, client: Client, args: Fields) -> HostedSession:
        """
        Find a session its pilot commands.

        Args:
            client: The client.
            args: What it says.

        Returns:
            The session.

        Raises:
            ProtocolError: The client is not its pilot.

        """
        session = self.find(client, args)
        if session.pilot is None or session.pilot.cid != client.party.cid:
            msg = 'The client is not the pilot of the session'
            raise ProtocolError(ErrorCode.NOT_PILOT, msg)

        return session

    async def pilot_session(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Take a session nobody pilots.

        Returns:
            Where the session stands: a client asking for no topic heard
            nothing of it since it was welcomed.

        """
        args.text('sid')
        session = self.find(client, args)
        await session.take(client.party)

        return session.summary

    async def release_session(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Let a session go without ending it.

        Returns:
            Nothing.

        """
        await self.piloted(client, args).release()

        return {}

    async def close_session(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        End a session.

        Returns:
            Nothing.

        """
        await self.piloted(client, args).close()

        return {}

    async def attach_source(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Feed a session with a cube.

        Returns:
            Nothing.

        """
        session = self.find(client, args)
        await session.attach(
            client.party,
            Fields(args.data.get('device'), 'device').data,
            args.text('facelets'),
        )

        return {}

    async def detach_source(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Stop feeding a session, by decision.

        Returns:
            Nothing.

        """
        session = self.find(client, args)
        if session.source is None or (
                session.source.cid != client.party.cid
        ):
            session = self.piloted(client, args)
        await session.detach()

        return {}

    async def scrambled(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Take the word of the solver that the cube is scrambled.

        Returns:
            Nothing.

        """
        session = self.piloted(client, args)
        clock = args.integer('clock', minimum=0)
        await session.act(lambda: session.engine.scrambled(clock))

        return {}

    async def skip(self, client: Client, args: Fields) -> dict[str, Any]:
        """
        Give a scramble up.

        Returns:
            Nothing.

        """
        session = self.piloted(client, args)
        await session.act(session.engine.skip)

        return {}

    async def start_attempt(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Start the time on a key, or at the end of the inspection.

        Returns:
            Nothing.

        """
        session = self.piloted(client, args)
        clock = args.integer('clock', minimum=0)
        await session.act(
            lambda: session.engine.start(client.party.cid, clock),
        )

        return {}

    async def stop_attempt(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Stop the time on a key.

        Returns:
            The time and the flag, nothing for a cancelled attempt.

        """
        session = self.piloted(client, args)
        clock = args.integer('clock', minimum=0)
        events = await session.act(
            lambda: session.engine.stop(client.party.cid, clock),
        )

        return next(
            (
                {'time': data['time'], 'flag': data['flag']}
                for topic, data in events if topic == RESULT_TOPIC
            ),
            {},
        )

    async def settle_attempt(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Decide of the attempt that just stopped.

        Returns:
            Rank of the next attempt.

        """
        session = self.piloted(client, args)
        verdict = args.text('verdict')
        then = args.text('then', 'next')
        rating = args.integer('rating', 0, 0)
        await session.act(
            lambda: session.engine.settle(verdict, then, rating),
        )

        return {'counter': session.engine.counter}
