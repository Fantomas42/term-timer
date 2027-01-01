"""The daemon: its door, its commands, and its end."""
import asyncio
import hmac
import json
import logging
import os
import secrets
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from typing import Final
from uuid import uuid4

from term_timer import __version__
from term_timer.constants import SOLVES_DIRECTORY
from term_timer.constants import TRAININGS_DIRECTORY
from term_timer.constants import TT_DIRECTORY
from term_timer.daemon.calculator import Calculator
from term_timer.daemon.drill import DrillSession
from term_timer.daemon.options import Race
from term_timer.daemon.options import SessionRequest
from term_timer.daemon.options import daily_scramble
from term_timer.daemon.options import read_request
from term_timer.daemon.queries import DOCTOR_QUERY
from term_timer.daemon.queries import QUERIES
from term_timer.daemon.queries import TRAININGS_QUERY
from term_timer.daemon.queries import Query
from term_timer.daemon.queries import ghost_query
from term_timer.daemon.queries import read_query
from term_timer.daemon.settings import InvalidConfigError
from term_timer.daemon.settings import SettingsReader
from term_timer.daemon.solving import SolvingSession
from term_timer.daemon.storage import StorageError
from term_timer.daemon.storage import kind_directory
from term_timer.daemon.training import TrainingSession
from term_timer.daemon.writing import Writing
from term_timer.daemon.writing import read_addition
from term_timer.daemon.writing import read_deletion
from term_timer.daemon.writing import read_edition
from term_timer.hosting.clients import Client
from term_timer.hosting.server import ServerOptions
from term_timer.hosting.server import SessionServer
from term_timer.hosting.session import HostedSession
from term_timer.protocol.discovery import DaemonAddress
from term_timer.protocol.discovery import remove_address
from term_timer.protocol.discovery import write_address
from term_timer.protocol.frames import DAEMON_SOURCE
from term_timer.protocol.frames import RELOADED_TOPIC
from term_timer.protocol.frames import STOPPING_TOPIC
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import Kind
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.frames import encode

logger = logging.getLogger(__name__)

HOST: Final = '127.0.0.1'

# Python lets a thread work 5ms before giving its turn to another, the
# whole budget between a move and its event
SWITCH_INTERVAL: Final = 0.0005


@dataclass(frozen=True)
class DaemonOptions(ServerOptions):
    """
    Where a daemon lives, and how patient it is.

    Attributes:
        home: Where it says where it listens.
        solves: Where the session files are.
        trainings: Where the training files are.

    """

    home: Path = TT_DIRECTORY
    solves: Path = SOLVES_DIRECTORY
    trainings: Path = TRAININGS_DIRECTORY


class Daemon(SessionServer):  # ruff: ignore[too-many-public-methods]
    """Server of the protocol, for the clients of one machine."""

    role = DAEMON_SOURCE

    options: DaemonOptions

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
        super().__init__(options or DaemonOptions())

        self.settings = settings
        self.token = secrets.token_urlsafe(24)
        self.started = time.time()
        self.worker = ThreadPoolExecutor(1, 'daemon-worker')
        self.calculator = Calculator(self.options.solves)

        self.restart = False

        self.commands.update({
            'session.open': self.open_session,
            'solves.add': self.add_solve,
            'solves.edit': self.edit_solve,
            'solves.delete': self.delete_solve,
            'daemon.status': self.status,
            'daemon.reload': self.reload,
            'daemon.stop': self.stop,
        })

    # Life of the daemon

    async def start(self) -> None:
        """Open the door, then say where it is."""
        sys.setswitchinterval(SWITCH_INTERVAL)
        self.calculator.warm_up()

        await self.listen(HOST)
        write_address(self.address, self.options.home)
        logger.info(
            'Listening on port %d, version %s, build %s',
            self.port, __version__, self.build,
        )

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
        remove_address(self.token, self.options.home)
        self.close_door()

        self.broadcast(STOPPING_TOPIC, {'restart': self.restart})
        await self.see_off()

        self.worker.shutdown()
        self.calculator.close()
        logger.info('Stopped')

    # The door

    @property
    def origins(self) -> frozenset[str]:
        """The pages of the web server of term-timer."""
        return self.settings.current.origins

    def trusts(self, hello: Fields) -> bool:
        """
        Tell whether a client read the token in the home of the user.

        Args:
            hello: Its first frame.

        Returns:
            True when it did.

        """
        return hmac.compare_digest(
            hello.text('token', '').encode('utf-8', 'surrogatepass'),
            self.token.encode(),
        )

    # Queries

    async def take_request(
            self, client: Client, frame: dict[str, Any],
    ) -> dict[str, Any] | None:
        """
        Take a request, a question being answered later.

        Args:
            client: The client asking.
            frame: The frame.

        Returns:
            What answers it, None for a question.

        """
        command = Fields(frame).text('command')
        if command in QUERIES:
            self.ask(client, command, frame)
            return None

        return await super().take_request(client, frame)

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
        if command in {TRAININGS_QUERY, DOCTOR_QUERY}:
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

    # Commands on sessions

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

    # Commands on the solves

    async def add_solve(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Write a solve made in a battle.

        Returns:
            How many solves its session has.

        """
        return {'total': await self.write(
            client, read_addition(args, self.options.solves),
        )}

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
