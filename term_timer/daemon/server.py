"""The daemon: its door, its commands, and its end."""
import asyncio
import hmac
import json
import logging
import os
import secrets
import sys
import time
from collections.abc import Awaitable
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Any
from typing import Final
from uuid import uuid4

from websockets.asyncio.server import Server
from websockets.asyncio.server import ServerConnection
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request
from websockets.http11 import Response

from term_timer import __version__
from term_timer.constants import SOLVES_DIRECTORY
from term_timer.constants import TRAININGS_DIRECTORY
from term_timer.constants import TT_DIRECTORY
from term_timer.daemon.calculator import Calculator
from term_timer.daemon.clients import QUEUE_SIZE
from term_timer.daemon.clients import Client
from term_timer.daemon.drill import DrillSession
from term_timer.daemon.options import Race
from term_timer.daemon.options import SessionRequest
from term_timer.daemon.options import daily_scramble
from term_timer.daemon.options import read_request
from term_timer.daemon.queries import QUERIES
from term_timer.daemon.queries import TRAININGS_QUERY
from term_timer.daemon.queries import Query
from term_timer.daemon.queries import ghost_query
from term_timer.daemon.queries import read_query
from term_timer.daemon.session import PILOT_DELAY
from term_timer.daemon.session import HostedSession
from term_timer.daemon.session import Party
from term_timer.daemon.settings import InvalidConfigError
from term_timer.daemon.settings import SettingsReader
from term_timer.daemon.solving import SolvingSession
from term_timer.daemon.storage import StorageError
from term_timer.daemon.storage import kind_directory
from term_timer.daemon.training import TrainingSession
from term_timer.daemon.writing import Writing
from term_timer.daemon.writing import read_deletion
from term_timer.daemon.writing import read_edition
from term_timer.engine.events import END_TOPIC
from term_timer.engine.events import RESULT_TOPIC
from term_timer.engine.events import End
from term_timer.protocol.build import fingerprint
from term_timer.protocol.discovery import DaemonAddress
from term_timer.protocol.discovery import remove_address
from term_timer.protocol.discovery import write_address
from term_timer.protocol.frames import CUBE_TOPICS
from term_timer.protocol.frames import DAEMON_SOURCE
from term_timer.protocol.frames import MAX_FRAME
from term_timer.protocol.frames import MERGED_TOPICS
from term_timer.protocol.frames import RELOADED_TOPIC
from term_timer.protocol.frames import STOPPING_TOPIC
from term_timer.protocol.frames import VERSION
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import CloseCode
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import Kind
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.frames import decode
from term_timer.protocol.frames import encode

logger = logging.getLogger(__name__)

HOST: Final = '127.0.0.1'

# A connection saying nothing holds a place for nobody
HELLO_DELAY: Final = 10.0

PING_DELAY: Final = 10.0

# What a client gets to read its last frames when the daemon stops
FLUSH_DELAY: Final = 2.0

# Python lets a thread work 5ms before giving its turn to another, the
# whole budget between a move and its event
SWITCH_INTERVAL: Final = 0.0005

Handler = Callable[[Client, Fields], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class DaemonOptions:
    """
    Where a daemon lives, and how patient it is.

    Attributes:
        home: Where it says where it listens.
        solves: Where the session files are.
        trainings: Where the training files are.
        pilot_delay: Seconds a session waits for a pilot.
        hello_delay: Seconds a connection has to say who it is.
        queue_size: Frames a client may be late by.

    """

    home: Path = TT_DIRECTORY
    solves: Path = SOLVES_DIRECTORY
    trainings: Path = TRAININGS_DIRECTORY
    pilot_delay: float = PILOT_DELAY
    hello_delay: float = HELLO_DELAY
    queue_size: int = QUEUE_SIZE


class Daemon:  # ruff: ignore[too-many-public-methods]
    """Server of the protocol, for the clients of one machine."""

    def __init__(
            self,
            settings: SettingsReader,
            options: DaemonOptions | None = None,
    ) -> None:
        """
        Prepare a daemon, not listening yet.

        Args:
            settings: The configuration.
            options: Where it lives.

        """
        self.settings = settings
        self.options = options or DaemonOptions()
        self.build = fingerprint()
        self.token = secrets.token_urlsafe(24)
        self.started = time.time()
        self.server: Server | None = None
        self.worker = ThreadPoolExecutor(1, 'daemon-worker')
        self.calculator = Calculator(self.options.solves)

        self.clients: dict[str, Client] = {}
        self.sessions: dict[str, HostedSession] = {}
        self.connections = 0
        self.sequence = 0

        self.stopping = asyncio.Event()
        self.restart = False

        self.commands: dict[str, Handler] = {
            'session.open': self.open_session,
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
            'solves.edit': self.edit_solve,
            'solves.delete': self.delete_solve,
            'daemon.status': self.status,
            'daemon.reload': self.reload,
            'daemon.stop': self.stop,
        }

    # Life of the daemon

    async def start(self) -> None:
        """Open the door, then say where it is."""
        sys.setswitchinterval(SWITCH_INTERVAL)
        self.calculator.warm_up()

        self.server = await serve(
            self.welcome, HOST, 0,
            process_request=self.check_origin,
            # Nothing leaves the machine, there is no size to spare
            compression=None,
            max_size=MAX_FRAME,
            ping_interval=PING_DELAY,
            ping_timeout=PING_DELAY,
            close_timeout=FLUSH_DELAY,
            server_header=None,
        )

        write_address(self.address, self.options.home)
        logger.info(
            'Listening on port %d, version %s, build %s',
            self.port, __version__, self.build,
        )

    @property
    def port(self) -> int:
        """Port given by the system."""
        if self.server is None:
            return 0

        return int(next(iter(self.server.sockets)).getsockname()[1])

    @property
    def address(self) -> DaemonAddress:
        """Where the daemon listens, for its clients to find it."""
        return DaemonAddress(
            os.getpid(), self.port, self.token, __version__, self.started,
        )

    def ask_to_stop(self, *, restart: bool = False) -> None:
        """
        Go for the end, whatever is under way.

        Args:
            restart: Whether another daemon follows.

        """
        self.restart = restart
        self.stopping.set()

    async def run(self) -> None:
        """Serve until told to stop, then end properly."""
        await self.start()
        try:
            await self.stopping.wait()
        finally:
            await self.shut()

    async def shut(self) -> None:
        """
        Stop, without losing an attempt already stopped.

        The address goes first, for no client to find a daemon about to
        leave. The sessions end next, their files being written, and the
        clients read all of it before the connection closes.
        """
        logger.info('Stopping, restart: %s', self.restart)
        self.stopping.set()
        remove_address(self.token, self.options.home)
        if self.server is not None:
            self.server.close(close_connections=False)

        self.broadcast(STOPPING_TOPIC, {'restart': self.restart})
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

        self.worker.shutdown()
        self.calculator.close()
        logger.info('Stopped')

    # The door

    async def check_origin(
            self, connection: ServerConnection, request: Request,
    ) -> Response | None:
        """
        Refuse the web pages, except the ones of term-timer.

        Any page open in a browser may try this address, and a browser
        always says which page it speaks for.

        Args:
            connection: The connection opening.
            request: What it asks for.

        Returns:
            The refusal, None to go on.

        """
        origins = request.headers.get_all('Origin')

        if all(
                origin in self.settings.current.origins
                for origin in origins
        ):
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
            refusal = self.refuse(hello)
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

        if not hmac.compare_digest(
                hello.text('token', '').encode('utf-8', 'surrogatepass'),
                self.token.encode(),
        ):
            return CloseCode.REFUSED, 'wrong token'

        if self.stopping.is_set():
            return CloseCode.STOPPING, 'stopping'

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
                'role': DAEMON_SOURCE,
                'version': __version__,
                'build': self.build,
            },
            'cid': cid,
            'ts': time.time(),
            'seq': self.sequence,
            'sessions': [
                session.summary for session in self.sessions.values()
            ],
        }))
        self.clients[cid] = client

        try:
            async for text in connection:
                if client.gone:
                    break
                await self.handle(client, text)
        except ConnectionClosed:
            pass
        finally:
            del self.clients[cid]
            client.forget()
            logger.info('Client %s gone, code %s', client.party,
                        connection.close_code)
            for session in list(self.sessions.values()):
                await session.leave(cid)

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
            request = Fields(frame)
            command = request.text('command')
            if command in QUERIES:
                self.ask(client, command, frame)
                return None
            return await self.execute(client, request)
        if kind == 'input':
            await self.take_input(client, Fields(frame))
            return None

        msg = f'Unexpected frame { str(kind)[:20]!r }'
        raise BadRequestError(msg)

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

    def ask(
            self, client: Client, command: str, frame: dict[str, Any],
    ) -> None:
        """
        Take a question, answered once it is computed.

        The frames that follow are not held meanwhile: a move may be
        among them.

        Args:
            client: The client asking.
            command: Name of the question.
            frame: The frame.

        """
        self.refuse_to_stay()

        query = read_query(
            command, Fields(frame.get('args')), self.settings.current,
        )
        if command == TRAININGS_QUERY:
            query.args['directory'] = self.options.trainings
        client.waits_for(
            self.reply(client, frame.get('id'), query), command,
        )

    async def reply(
            self, client: Client, number: object, query: Query,
    ) -> None:
        """
        Compute an answer, and send it.

        Args:
            client: The client asking.
            number: Its number for the question.
            query: The question.

        """
        started = time.monotonic()
        try:
            text = await self.calculator.answer(
                query, sparing=bool(self.sessions),
            )
        except ProtocolError as error:
            logger.info('No %s for %s: %s', query.command, client.party,
                        error)
            client.tell(encode({
                'type': 'response', 'id': number, 'error': error.as_error,
            }))
        except Exception as error:
            # No process left to compute it, above all
            logger.exception('Bug in %s', query.command)
            client.tell(encode({
                'type': 'response', 'id': number, 'error': ProtocolError(
                    ErrorCode.INTERNAL, type(error).__name__,
                ).as_error,
            }))
        else:
            # Spelled where it was computed, and never read again here
            client.tell(
                f'{{"type":"response","id":{ json.dumps(number) },'
                f'"ok":{ text }}}',
            )
            logger.info(
                '%s for %s: %d bytes in %.0fms', query.command,
                client.party, len(text),
                (time.monotonic() - started) * 1000,
            )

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
        pilot = session.pilot.cid if session.pilot else ''

        for cid, client in list(self.clients.items()):
            if cid != origin and (cid == pilot or client.follows(topic)):
                client.tell(text, merge)

        if topic == END_TOPIC:
            self.sessions.pop(session.sid, None)
            if session.abandon is not None:
                session.abandon.cancel()
            logger.info('Session %s ended: %s', session.sid, data)

    def broadcast(self, topic: str, data: dict[str, Any]) -> None:
        """
        Tell an event of the daemon to every client.

        Args:
            topic: The topic.
            data: What happened.

        """
        text = self.envelop(topic, data, DAEMON_SOURCE, '')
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
            source: Kind of the session, or the daemon.
            sid: The session, empty for the daemon.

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
        Refuse what would outlive the daemon.

        Raises:
            ProtocolError: The daemon stops.

        """
        if self.stopping.is_set():
            msg = 'The daemon stops'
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

    async def open_session(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Open a session, its client becoming the pilot.

        Returns:
            The identifier of the session.

        Raises:
            ProtocolError: The daemon stops, or cannot read the solves.
            BadRequestError: The kind or an option means nothing.

        """
        self.refuse_to_stay()

        kind = args.text('kind', Kind.SOLVE)
        if kind not in set(Kind):
            msg = f'Unknown kind of session { kind[:20]!r }'
            raise BadRequestError(msg)

        request = await self.find_race(read_request(
            Fields(args.data.get('options'), 'options'),
            self.settings.current, Kind(kind),
        ))

        # Finding a race takes a while
        self.refuse_to_stay()

        session = self.host(request)
        self.sessions[session.sid] = session
        try:
            await session.open(client.party)
        except ProtocolError:
            self.sessions.pop(session.sid, None)
            raise

        return {'sid': session.sid}

    def host(self, request: SessionRequest) -> HostedSession:
        """
        Prepare what hosts a session, according to its kind.

        Args:
            request: The session to open.

        Returns:
            The session, not opened yet.

        """
        sid = uuid4().hex[:8]
        hosting: dict[str, Any] = {
            'worker': self.worker,
            'publish': self.publish,
            'pilot_delay': self.options.pilot_delay,
        }

        if request.kind is Kind.DRILL:
            return DrillSession(sid, request, **hosting)
        if request.kind is Kind.TRAIN:
            return TrainingSession(
                sid, request, directory=self.options.trainings, **hosting,
            )

        return SolvingSession(
            sid, request, directory=self.options.solves, **hosting,
        )

    async def find_race(self, request: SessionRequest) -> SessionRequest:
        """
        Find the scramble of a race.

        Args:
            request: The session asked for, its race being named only.

        Returns:
            The session to open.

        Raises:
            ProtocolError: The reference names nothing, or nothing that
                can be raced.

        """
        if request.kind not in {Kind.DAILY, Kind.GHOST}:
            return request

        cube_size = request.rules.cube_size
        kind_directory(self.options.solves, request.kind).mkdir(
            parents=True, exist_ok=True,
        )

        if request.kind is Kind.DAILY:
            day = request.target['date']
            scramble = await asyncio.get_running_loop().run_in_executor(
                self.worker, daily_scramble, cube_size, day,
            )
            return request.racing(day, Race(scramble))

        # Finding it reads every solve
        found = json.loads(await self.calculator.answer(
            ghost_query(cube_size, request.target),
            sparing=bool(self.sessions),
        ))
        if not found['analysable']:
            msg = (
                f'Reference { found["label"] } has no reconstruction to '
                'race (DNF or not analysable).'
            )
            raise ProtocolError(ErrorCode.NOT_ALLOWED, msg)

        return request.racing(found['key'], Race(
            found['solve']['scramble'], found['label'], found['solve'],
        ))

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

    # Commands on the solves already written

    async def edit_solve(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Change the flag or the comment of a solve.

        Returns:
            How many solves its session has.

        """
        return {'total': await self.write(
            client, read_edition(args, self.options.solves),
        )}

    async def delete_solve(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Remove a solve for good.

        Returns:
            How many solves its session has left.

        """
        deletion = read_deletion(args, self.options.solves)
        total = await self.write(client, deletion)
        for session in self.sessions.values():
            session.solve_removed(deletion.store.path)

        return {'total': total}

    async def write(self, client: Client, writing: Writing) -> int:
        """
        Change a session file, after the writings already asked for.

        Args:
            client: The client asking.
            writing: What does it.

        Returns:
            How many solves the file has then.

        Raises:
            ProtocolError: The daemon stops, the solve is not the one
                designated, or nothing could be written.

        """
        self.refuse_to_stay()
        try:
            total = await asyncio.get_running_loop().run_in_executor(
                self.worker, writing.run,
            )
        except StorageError as error:
            logger.exception('%s cannot write', client.party)
            raise ProtocolError(
                ErrorCode.STORAGE_FAILED, str(error),
            ) from error

        logger.info('%s wrote %s', client.party, writing.store.path.name)

        return total

    # Commands on the daemon

    async def status(self, _client: Client, _args: Fields) -> dict[str, Any]:
        """
        Tell how the daemon is.

        Returns:
            Its version, its age, and who is there.

        """
        return {
            'version': __version__,
            'build': self.build,
            'pid': os.getpid(),
            'started': self.started,
            'sessions': [
                {
                    'sid': session.sid,
                    'kind': session.request.kind,
                    'name': session.request.name or 'default',
                    'state': str(session.engine.state),
                    **session.parties,
                }
                for session in self.sessions.values()
            ],
            'clients': [
                client.summary for client in self.clients.values()
                if not client.gone
            ],
        }

    async def reload(self, _client: Client, _args: Fields) -> dict[str, Any]:
        """
        Read the configuration again.

        Returns:
            The settings that changed.

        Raises:
            ProtocolError: It cannot be read, the former one is kept.

        """
        try:
            # With the writes and the draws, that read the settings
            changed = await asyncio.get_running_loop().run_in_executor(
                self.worker, self.settings.reload,
            )
        except InvalidConfigError as error:
            logger.warning('Configuration refused: %s', error)
            raise ProtocolError(
                ErrorCode.INVALID_CONFIG, str(error),
            ) from error

        self.broadcast(RELOADED_TOPIC, {'changed': changed})

        return {'changed': changed}

    async def stop(self, client: Client, args: Fields) -> dict[str, Any]:
        """
        Stop the daemon, unless a session is open.

        Returns:
            Nothing.

        Raises:
            ProtocolError: A session is open.

        """
        restart = args.flag('restart')
        if self.sessions and not args.flag('force'):
            msg = f'{ len(self.sessions) } session(s) open'
            raise ProtocolError(ErrorCode.BUSY, msg)

        logger.info('Client %s stops the daemon', client.party)
        self.ask_to_stop(restart=restart)

        return {}
