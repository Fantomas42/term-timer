"""The arena: its door, its room, and its end."""
import asyncio
import errno
import hmac
import logging
import secrets
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from dataclasses import field
from random import SystemRandom
from typing import Any
from typing import Final
from typing import NoReturn
from typing import override
from uuid import uuid4

from cubing_algs.algorithm import Algorithm
from cubing_algs.constants import DEFAULT_CUBE_SIZE
from websockets.asyncio.server import ServerConnection

from term_timer import __version__
from term_timer.arena.clocks import CLOCK_PERIOD
from term_timer.arena.clocks import ClientClock
from term_timer.arena.door import Certificate
from term_timer.arena.door import lan_address
from term_timer.arena.options import NAME_LENGTH
from term_timer.arena.options import Introduction
from term_timer.arena.options import MatchRequest
from term_timer.arena.options import read_introduction
from term_timer.arena.options import read_match
from term_timer.arena.options import read_role
from term_timer.arena.options import read_rules
from term_timer.arena.options import read_ruling
from term_timer.arena.options import readable
from term_timer.arena.session import HELD_TOPICS
from term_timer.arena.session import MatchSession
from term_timer.constants import SECOND
from term_timer.engine.events import EngineError
from term_timer.engine.events import Event
from term_timer.engine.match import MatchEngine
from term_timer.engine.room import EMPTY_DELAY
from term_timer.engine.room import MATCH_RESULT_TOPIC
from term_timer.engine.room import Role
from term_timer.engine.room import Room
from term_timer.engine.room import RoomEvent
from term_timer.engine.room import RoomPhase
from term_timer.hosting.clients import Client
from term_timer.hosting.server import ServerOptions
from term_timer.hosting.server import SessionServer
from term_timer.hosting.session import LATEST_CLOCK
from term_timer.hosting.session import HostedSession
from term_timer.hosting.session import Party
from term_timer.logger import spawn
from term_timer.protocol.frames import ARENA_SOURCE
from term_timer.protocol.frames import CLOCK_TOPIC
from term_timer.protocol.frames import MATCH_KIND
from term_timer.protocol.frames import TELL_TOPIC
from term_timer.protocol.frames import CloseCode
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.frames import decode
from term_timer.protocol.frames import encode
from term_timer.protocol.invitation import CODE_LENGTH
from term_timer.protocol.invitation import CODE_LETTERS
from term_timer.protocol.invitation import USUAL_PORT
from term_timer.protocol.invitation import Invitation
from term_timer.scrambler import scrambler

logger = logging.getLogger(__name__)

EVERYWHERE: Final = '0.0.0.0'  # ruff: ignore[hardcoded-bind-all-interfaces]

# Seconds an arena waits for its room to be opened
OPENING_DELAY: Final = EMPTY_DELAY / SECOND

# Asked to the room from the event loop, at a date it is given
Given = Callable[[Room, int], list[RoomEvent]]


@dataclass(frozen=True)
class ArenaOptions(ServerOptions):
    """
    Where an arena is, and how patient it is.

    Attributes:
        host: The address it listens on.
        port: The port it asks for, another one being taken when it is
            busy.
        address: What the invitation says, found when empty.
        opening_delay: Seconds it waits for its room to be opened.
        clock_period: Seconds between two questions about a clock.

    """

    host: str = EVERYWHERE
    port: int = USUAL_PORT
    address: str = ''
    opening_delay: float = OPENING_DELAY
    clock_period: float = CLOCK_PERIOD


@dataclass
class Guest:
    """
    A client of the arena, and who is behind it.

    Attributes:
        client: The client.
        introduction: Who it proved to be.
        starter: Whether it has the token of the arena.
        inside: Whether it is in the room.
        clock: Its clock, forgotten each time it joins.
        ticker: What asks for its time.

    """

    client: Client
    introduction: Introduction
    starter: bool
    inside: bool = False
    clock: ClientClock = field(default_factory=ClientClock)
    ticker: asyncio.Task[None] | None = None

    @property
    def player(self) -> str:
        """Identifier of the player."""
        return self.introduction.player

    @property
    def party(self) -> Party:
        """What the sessions know of it."""
        return self.client.party

    def go_out(self) -> None:
        """Hear nothing of the room any more."""
        self.inside = False
        if self.ticker is not None:
            self.ticker.cancel()
            self.ticker = None


class Arena(SessionServer):  # ruff: ignore[too-many-public-methods]
    """
    Server of the protocol, for the players of a local network.

    The room decides of everything. The arena tells it the date, wakes it
    when it asked to be, draws its scrambles, and tells everyone what it
    answers.
    """

    role = ARENA_SOURCE

    options: ArenaOptions

    def __init__(self, options: ArenaOptions | None = None) -> None:
        """
        Prepare an arena, not listening yet.

        Args:
            options: Where it is.

        """
        super().__init__(options or ArenaOptions())

        self.token = secrets.token_urlsafe(24)
        self.certificate = Certificate()
        self.worker = ThreadPoolExecutor(1, 'arena-worker')
        self.random = SystemRandom()

        self.room: Room | None = None
        self.guests: dict[str, Guest] = {}
        # The connection of each player, the last one when several try
        self.present: dict[str, Guest] = {}

        # What wakes the room, or stops an arena nobody opens
        self.alarm: asyncio.TimerHandle | None = None
        self.drawing: asyncio.Task[None] | None = None

        self.commands.update({
            'session.pilot': self.never,
            'session.release': self.never,
            'session.close': self.never,
            'room.open': self.open_room,
            'room.join': self.join_room,
            'room.ready': self.set_ready,
            'room.leave': self.leave_room,
            'room.remove': self.remove_member,
            'room.judge': self.judge_result,
        })

    # Life of the arena

    async def start(self) -> None:
        """
        Open the door, and be ready to draw.

        Raises:
            OSError: Nothing can be listened to there.

        """
        # The first scramble loads the tables of the solver, a tenth of a
        # second the first false start would wait for
        await asyncio.get_running_loop().run_in_executor(
            self.worker, self.draw_scramble,
        )

        secrecy = self.certificate.secrecy
        try:
            await self.listen(self.options.host, self.options.port, secrecy)
        except OSError as error:
            if error.errno != errno.EADDRINUSE:
                raise
            logger.warning('Port %d is taken', self.options.port)
            await self.listen(self.options.host, 0, secrecy)

        self.alarm = asyncio.get_running_loop().call_later(
            self.options.opening_delay, self.give_up,
        )
        logger.info(
            'Listening on port %d, version %s, build %s, certificate %s',
            self.port, __version__, self.build,
            self.certificate.fingerprint,
        )

    def give_up(self) -> None:
        """Stop, nobody having opened the room."""
        logger.info('Nobody opened the room')
        self.stopping.set()

    def ask_to_stop(self) -> None:
        """Go for the end, whatever is under way."""
        self.stopping.set()

    async def run(self) -> None:
        """Serve until the room closes, once started."""
        try:
            await self.stopping.wait()
        finally:
            await self.shut()

    async def shut(self) -> None:
        """Stop, everyone being told why their session ends."""
        logger.info('Stopping')
        self.close_door()

        if self.room is not None:
            with suppress(ProtocolError):
                self.conduct(lambda room, now: room.shut(now))
        if self.alarm is not None:
            self.alarm.cancel()
        if self.drawing is not None:
            self.drawing.cancel()

        await self.see_off()

        self.worker.shutdown()
        logger.info('Stopped')

    # The door

    @override
    def trusts(self, hello: Fields) -> bool:
        """
        Tell whether a client does not pretend to have started the arena.

        Args:
            hello: Its first frame.

        Returns:
            True without a token, or with the right one.

        """
        return not hello.text('token', '') or self.is_starter(hello)

    def is_starter(self, hello: Fields) -> bool:
        """
        Tell whether a client comes from who started the arena.

        Args:
            hello: Its first frame.

        Returns:
            True with the token of the arena.

        """
        return hmac.compare_digest(
            hello.text('token', '').encode('utf-8', 'surrogatepass'),
            self.token.encode(),
        )

    @override
    async def examine(
            self, connection: ServerConnection, hello: Fields,
    ) -> tuple[CloseCode, str] | None:
        """
        Ask a player to prove that they hold their key.

        Args:
            connection: The connection.
            hello: Its first frame.

        Returns:
            The code and the reason of the refusal, None to let in.

        """
        identity = read_introduction(hello).identity
        nonce = secrets.token_urlsafe(24)

        async with asyncio.timeout(self.options.hello_delay):
            await connection.send(
                encode({'type': 'challenge', 'nonce': nonce}),
            )
            proof = Fields(decode(await connection.recv()))

        if proof.data.get('type') != 'proof':
            return CloseCode.BAD_HELLO, 'no proof'
        if not identity.signed(
                proof.text('signature'), nonce, self.certificate.fingerprint,
        ):
            return CloseCode.REFUSED, 'wrong proof'

        return None

    @override
    def admit(self, connection: ServerConnection, hello: Fields) -> Client:
        """
        Let a player in, who is not in the room yet.

        Args:
            connection: Their connection.
            hello: Their first frame.

        Returns:
            The client.

        """
        introduction = read_introduction(hello)
        client = super().admit(connection, hello)
        client.party = Party(client.party.cid, introduction.name)
        self.guests[client.party.cid] = Guest(
            client, introduction, self.is_starter(hello),
        )

        return client

    @property
    @override
    def shown_sessions(self) -> list[dict[str, Any]]:
        """None: a client coming is in no room yet."""
        return []

    @override
    async def miss(self, client: Client) -> None:
        """
        Keep the seat of a player whose connection is gone.

        Args:
            client: The client.

        """
        guest = self.guests.pop(client.party.cid)
        guest.go_out()

        if self.present.get(guest.player) is not guest:
            # They left, were removed, or are back already
            return
        del self.present[guest.player]

        def lost(room: Room, now: int) -> list[RoomEvent]:
            session = self.session_of(guest.player)
            if session is not None:
                session.change_hands(None)
            return room.lose(guest.player, now)

        with suppress(ProtocolError):
            self.conduct(lost)

    # The room, and the date

    def conduct(self, given: Given) -> list[RoomEvent]:
        """
        Give the room an input, and tell everyone what it answers.

        Args:
            given: The input, called with the room and the date.

        Returns:
            What the room answered, already told.

        Raises:
            ProtocolError: The input is refused.

        """
        room = self.room
        if room is None:
            msg = 'No room is open'
            raise ProtocolError(ErrorCode.NOT_FOUND, msg)

        now = time.monotonic_ns()
        try:
            events = given(room, now)
        except EngineError as error:
            # What was due before the input is still to be told
            self.spread(room.advance(now))
            raise ProtocolError(
                error.code, str(error), error.state,
            ) from error
        except Exception as error:
            logger.exception('Bug in room %s', room.code)
            raise ProtocolError(
                ErrorCode.INTERNAL, type(error).__name__,
            ) from error
        else:
            self.spread(events)
        finally:
            self.look_ahead(room)

        return events

    def conduct_engine(
            self,
            player: str,
            given: Callable[[MatchEngine], list[Event]],
    ) -> list[RoomEvent]:
        """
        Give an input to the engine of a player.

        Args:
            player: The player.
            given: The input.

        Returns:
            What the room answered, already told.

        """
        return self.conduct(
            lambda room, now: room.act(player, given, now),
        )

    def look_ahead(self, room: Room) -> None:
        """
        Do what the room asks for, and see when to wake it.

        Args:
            room: The room.

        """
        if self.alarm is not None:
            self.alarm.cancel()
            self.alarm = None

        if room.phase is RoomPhase.CLOSED:
            self.stopping.set()
            return

        if room.demand is not None and self.drawing is None:
            self.drawing = spawn(self.draw(), 'draw')

        date = room.deadline
        if date is not None:
            self.alarm = asyncio.get_running_loop().call_later(
                (date - time.monotonic_ns()) / SECOND, self.wake,
            )

    def wake(self) -> None:
        """Do what is due in the room."""
        with suppress(ProtocolError):
            self.conduct(lambda room, now: room.advance(now))

    async def draw(self) -> None:
        """Draw the next scramble, without holding the moves meanwhile."""
        try:
            scramble = await asyncio.get_running_loop().run_in_executor(
                self.worker, self.draw_scramble,
            )
        finally:
            self.drawing = None

        with suppress(ProtocolError):
            self.conduct(lambda room, now: room.prepare(scramble, now))

    def draw_scramble(self) -> Algorithm:
        """
        Draw a scramble nobody can guess, in the worker thread.

        Returns:
            The scramble.

        """
        return scrambler(DEFAULT_CUBE_SIZE, 0, rng=self.random)[0]

    # What happens, told to whoever is in the room

    def spread(self, events: list[RoomEvent]) -> None:
        """
        Tell what a room decided.

        Args:
            events: What there is to tell, in order.

        """
        for event in events:
            if not event.sid:
                if event.topic == MATCH_RESULT_TOPIC:
                    logger.info('Result: %s', event.data)
                self.tell_room(event.topic, event.data)
                continue

            session = self.sessions[event.sid]
            if event.private:
                self.whisper(session, event.topic, event.data)
            else:
                session.tell(Event(event.topic, event.data))

    def tell_room(self, topic: str, data: dict[str, Any]) -> None:
        """
        Tell an event of the room to whoever is in it.

        Args:
            topic: The topic.
            data: What happened.

        """
        text = self.envelop(topic, data, self.role, '')
        for guest in self.guests.values():
            if guest.inside and guest.client.follows(topic):
                guest.client.tell(text)

    def whisper(
            self, session: HostedSession, topic: str, data: dict[str, Any],
    ) -> None:
        """
        Tell an event of a session to its player alone.

        Args:
            session: The session.
            topic: The topic.
            data: What happened.

        """
        if session.pilot is None:
            return

        guest = self.guests.get(session.pilot.cid)
        if guest is not None and guest.inside:
            guest.client.tell(
                self.envelop(topic, data, MATCH_KIND, session.sid),
            )

    @override
    def hears(
            self, client: Client, session: HostedSession, topic: str,
    ) -> bool:
        """
        Tell whether an event of a session is for a client.

        Args:
            client: The client.
            session: The session.
            topic: The topic.

        Returns:
            True in the room only, the moves of the others being held
            back until the end of the match.

        """
        if not self.guests[client.party.cid].inside:
            return False
        if session.pilot is not None and (
                session.pilot.cid == client.party.cid
        ):
            return True

        return topic not in HELD_TOPICS and client.follows(topic)

    # Commands on the room

    async def open_room(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Open the room, its client becoming the host.

        Returns:
            The invitation, and what joining a room answers.

        Raises:
            ProtocolError: The client did not start the arena, or there
                is a room already.

        """
        self.refuse_to_stay()

        guest = self.guests[client.party.cid]
        if not guest.starter:
            msg = 'Only who started the arena opens its room'
            raise ProtocolError(ErrorCode.NOT_ALLOWED, msg)
        if self.room is not None:
            msg = 'The arena has a room already'
            raise ProtocolError(ErrorCode.BUSY, msg)

        # Everything is read first: a room is open once for all
        rules = read_rules(Fields(args.data.get('rules'), 'rules'))
        name = readable(args.text('name', ''), NAME_LENGTH)
        code = ''.join(
            secrets.choice(CODE_LETTERS) for _ in range(CODE_LENGTH)
        )
        role = read_role(args)
        request = read_match(code, rules.matches, args)

        now = time.monotonic_ns()
        self.room = Room(
            code, name or client.party.name, rules, now,
            time.time() - now / SECOND,
        )
        logger.info('Room %s opened by %s: %s', code, guest.party, rules)

        self.enter(guest, role, request)

        return {
            'invitation': Invitation(
                self.options.address or lan_address(), self.port,
                code, self.certificate.fingerprint,
            ).link,
            **self.standing(guest),
        }

    async def join_room(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Come in the room, or take a seat back.

        Returns:
            Where the room stands.

        Raises:
            ProtocolError: There is no such room, or no place in it.

        """
        self.refuse_to_stay()

        guest = self.guests[client.party.cid]
        code = args.text('room').strip().upper()
        room = self.room
        if room is None or room.code != code:
            msg = f'No room { code[:20]!r }'
            raise ProtocolError(ErrorCode.NOT_FOUND, msg)

        role = read_role(args)
        request = read_match(code, room.rules.matches, args)

        # Asked again by who is there, nothing changes: joining for good
        # would take their cube for lost
        if not guest.inside or (
                role is Role.PLAYER and self.session_of(guest.player) is None
        ):
            self.enter(guest, role, request)

        return self.standing(guest)

    async def set_ready(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Take the word of a player wanting to play, or to wait.

        Returns:
            Nothing.

        """
        guest = self.inside(client)
        ready = args.flag('ready', default=True)
        self.conduct(
            lambda room, now: room.set_ready(guest.player, now, ready=ready),
        )

        return {}

    async def leave_room(
            self, client: Client, _args: Fields,
    ) -> dict[str, Any]:
        """
        Give a seat up.

        Returns:
            Nothing.

        """
        guest = self.inside(client)
        self.conduct(lambda room, now: room.leave(guest.player, now))
        guest.go_out()
        del self.present[guest.player]
        logger.info('%s left', guest.party)

        return {}

    async def remove_member(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Make someone leave, by decision of the host.

        Returns:
            Nothing.

        """
        guest = self.inside(client)
        player = args.text('player')
        self.conduct(
            lambda room, now: room.remove(guest.player, player, now),
        )
        logger.info('%s removed %s', guest.party, player)

        removed = self.present.pop(player, None)
        if removed is not None:
            removed.go_out()
            removed.client.dismiss(CloseCode.REMOVED)

        return {}

    async def judge_result(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Decide of a doubtful result, by decision of the host.

        Returns:
            Nothing.

        """
        guest = self.inside(client)
        match, player = args.text('match'), args.text('player')
        ruling = read_ruling(args)
        self.conduct(lambda room, now: room.judge(
            guest.player, match, player, ruling, now,
        ))
        logger.info(
            '%s judged %s in %s: %s', guest.party, player, match, ruling,
        )

        return {}

    @staticmethod
    async def never(_client: Client, _args: Fields) -> NoReturn:
        """
        Refuse what the room decides of.

        Raises:
            ProtocolError: Always.

        """
        msg = 'The room holds the sessions of its players'
        raise ProtocolError(ErrorCode.NOT_ALLOWED, msg)

    @override
    async def attach_source(
            self, client: Client, args: Fields,
    ) -> dict[str, Any]:
        """
        Take the cube of a player, for their own session.

        Returns:
            Nothing.

        """
        self.piloted(client, args)

        return await super().attach_source(client, args)

    # Who is there

    def inside(self, client: Client) -> Guest:
        """
        Find who is behind a client, in the room.

        Args:
            client: The client.

        Returns:
            The guest.

        Raises:
            ProtocolError: They are not in the room.

        """
        guest = self.guests[client.party.cid]
        if not guest.inside:
            msg = 'The client is in no room'
            raise ProtocolError(ErrorCode.NOT_FOUND, msg)

        return guest

    def session_of(self, player: str) -> MatchSession | None:
        """
        Find the session of a player.

        Args:
            player: The player.

        Returns:
            Their session, None for a spectator.

        """
        return next(
            (
                session for session in self.sessions.values()
                if isinstance(session, MatchSession)
                and session.player == player
            ),
            None,
        )

    def enter(self, guest: Guest, role: Role, request: MatchRequest) -> None:
        """
        Bring a client in the room, and start asking for its time.

        A player who was there takes back the session they had, the one
        prepared here being dropped.

        Args:
            guest: The client.
            role: What it comes for.
            request: The session of a new player.

        """
        player = guest.player
        prepared = MatchSession(
            uuid4().hex[:8], player, self.conduct_engine,
            request=request, worker=self.worker, publish=self.publish,
        )

        def joined(room: Room, now: int) -> list[RoomEvent]:
            events = room.join(
                player, guest.introduction.name, now,
                kind=guest.introduction.kind, role=role,
                sid=prepared.sid, engine=prepared.engine,
            )

            former = self.present.get(player)
            if former is not None and former is not guest:
                former.go_out()
                former.client.dismiss(CloseCode.REPLACED)
            self.present[player] = guest

            if room.members[player].sid == prepared.sid:
                self.sessions[prepared.sid] = prepared
            session = self.session_of(player)
            if session is not None:
                session.change_hands(guest.party)

            return events

        self.conduct(joined)
        logger.info('%s is in, as a %s: %s', guest.party, role, player)

        # From now on: what was told before is in the answer
        guest.go_out()
        guest.inside = True
        guest.clock = ClientClock()
        self.ask_time(guest)
        guest.ticker = spawn(
            self.keep_time(guest), f'clock-{ guest.party.cid }',
        )

    def standing(self, guest: Guest) -> dict[str, Any]:
        """
        Tell a client that just came where the room stands.

        Args:
            guest: The client.

        Returns:
            The room, the results and the steps of its match, and the
            sessions of its players.

        Raises:
            ProtocolError: The room closed meanwhile.

        """
        if self.room is None:
            msg = 'No room is open'
            raise ProtocolError(ErrorCode.NOT_FOUND, msg)

        session = self.session_of(guest.player)

        return {
            'room': self.room.code,
            'sid': session and session.sid,
            'snapshot': dict(self.room.snapshot),
            'results': self.room.results,
            'steps': self.room.steps,
            'sessions': [
                session.summary for session in self.sessions.values()
            ],
        }

    # The clocks

    async def keep_time(self, guest: Guest) -> None:
        """
        Ask a client for its time, as long as it is there.

        Args:
            guest: The client.

        """
        while 42:
            await asyncio.sleep(self.options.clock_period)
            self.ask_time(guest)

    def ask_time(self, guest: Guest) -> None:
        """
        Ask a client for its time.

        Args:
            guest: The client.

        """
        guest.client.tell(self.envelop(
            CLOCK_TOPIC, {'ping': guest.clock.ask(time.monotonic_ns())},
            self.role, '',
        ))

    @override
    async def take_input(self, client: Client, frame: Fields) -> None:
        """
        Take what a client sees of its cube, or its time.

        Args:
            client: The client.
            frame: The frame.

        """
        if frame.text('topic') != TELL_TOPIC:
            await super().take_input(client, frame)
            return

        now = time.monotonic_ns()
        guest = self.guests[client.party.cid]
        data = Fields(frame.data.get('data'), 'data')
        offset = guest.clock.tell(
            data.integer('ping'),
            data.integer('clock', minimum=0, maximum=LATEST_CLOCK),
            now,
        )
        if not guest.inside:
            # Asked before they left
            return

        self.conduct(
            lambda room, now: room.tell_clock(guest.player, offset, now),
        )
        if guest.clock.opening:
            self.ask_time(guest)
