"""A session of a server: the engine, the clock, the clients."""
import asyncio
import logging
import time
from collections.abc import Callable
from concurrent.futures import Executor
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Final
from typing import NamedTuple
from typing import Protocol

from term_timer.engine.cube import FollowedCube
from term_timer.engine.events import END_TOPIC
from term_timer.engine.events import PROGRESS_TOPIC
from term_timer.engine.events import SCRAMBLE_TOPIC
from term_timer.engine.events import Demand
from term_timer.engine.events import Draw
from term_timer.engine.events import End
from term_timer.engine.events import EngineError
from term_timer.engine.events import Event
from term_timer.engine.events import Keep
from term_timer.engine.events import Result
from term_timer.engine.events import Settle
from term_timer.engine.events import State
from term_timer.engine.session import SessionEngine
from term_timer.engine.session import SessionOptions
from term_timer.logger import spawn
from term_timer.protocol.frames import CUBE_HOLDS
from term_timer.protocol.frames import CUBE_ROTATION_RE
from term_timer.protocol.frames import CUBE_TOPICS
from term_timer.protocol.frames import FACE_MOVE_RE
from term_timer.protocol.frames import FACELETS_TOPIC
from term_timer.protocol.frames import HISTORY_TOPIC
from term_timer.protocol.frames import HOLD_TOPIC
from term_timer.protocol.frames import INFO_TOPIC
from term_timer.protocol.frames import LINK_TOPIC
from term_timer.protocol.frames import MOVE_TOPIC
from term_timer.protocol.frames import ROTATION_TOPIC
from term_timer.protocol.frames import STATS_TOPIC
from term_timer.protocol.frames import STICKY_TOPICS
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import ProtocolError

if TYPE_CHECKING:
    from term_timer.solve import SolveData

logger = logging.getLogger(__name__)

# Nanoseconds a clock may count: three centuries
LATEST_CLOCK: Final = 2 ** 63 - 1

# Time left to a client to take back a session without a pilot
PILOT_DELAY: Final = 60.0

CRASHED: Final = 'crashed'


class KeepingError(Exception):
    """What a session keeps cannot be read or written."""


class HostedRequest(Protocol):
    """What a session has to know of what was asked for."""

    @property
    def name(self) -> str:
        """Name of the session, empty for the default one."""

    @property
    def kind(self) -> str:
        """Kind of the session."""

    @property
    def routine(self) -> bool:
        """Whether it is the step of a routine."""

    @property
    def rules(self) -> SessionOptions:
        """What the engine needs to know."""

    @property
    def as_options(self) -> dict[str, Any]:
        """The options, the way ``session.info`` carries them."""


class Party(NamedTuple):
    """A client having a role in a session."""

    cid: str
    name: str


class Kept(NamedTuple):
    """
    What became of an attempt that just stopped.

    Attributes:
        extras: What there is to tell of it, besides its result.
        saved: Whether its file has it.
        details: What its result has to say of this kind only.

    """

    extras: list[Event]
    saved: bool = False
    details: dict[str, Any] | None = None


Publisher = Callable[['HostedSession', str, dict[str, Any], str], None]


class HostedSession:  # ruff: ignore[too-many-public-methods]
    """
    A session, whoever comes and goes around it.

    The engine decides. What it may not do is done here: drawing the
    scrambles, writing the attempts, reading the clock, and telling what
    happens. One input at a time goes through the engine, until all it
    demands is done: the lock keeps the others waiting.
    """

    def __init__(
            self,
            sid: str,
            request: HostedRequest,
            *,
            worker: Executor,
            publish: Publisher,
            pilot_delay: float = PILOT_DELAY,
    ) -> None:
        """
        Prepare a session, not opened yet.

        Args:
            sid: Identifier of the session.
            request: What the client asked for.
            worker: The one thread touching the files.
            publish: How to tell an event to the clients, the last
                argument being the client it comes from.
            pilot_delay: Seconds the session waits for a pilot.

        """
        self.sid = sid
        self.request = request
        self.worker = worker
        self.publish = publish
        self.pilot_delay = pilot_delay

        self.engine = self.build_engine()

        self.pilot: Party | None = None
        self.source: Party | None = None
        self.device: dict[str, Any] = {}
        # Move already told, and not in the hands of the engine yet
        self.passing = ''

        self.snapshot: dict[str, dict[str, Any]] = {}
        self.lock = asyncio.Lock()
        self.abandon: asyncio.Task[None] | None = None

        # Epoch second of the attempt, the one of its scramble
        self.date = 0

    # Life of the session

    async def open(self, pilot: Party) -> None:
        """
        Open the session, up to its first scramble.

        Args:
            pilot: The client opening it.

        Raises:
            ProtocolError: What it was asked cannot be read, or done.

        """
        self.pilot = pilot
        try:
            await self.work(self.load)
        except KeepingError as error:
            raise ProtocolError(
                ErrorCode.STORAGE_FAILED, str(error),
            ) from error

        logger.info(
            'Session %s opened by %s: %s', self.sid, pilot, self.request,
        )

        self.tell_info()
        self.tell(Event(STATS_TOPIC, await self.work(self.stats)))
        await self.act(self.engine.open)

    async def take(self, pilot: Party) -> None:
        """
        Give the session a pilot.

        Args:
            pilot: The client taking it.

        Raises:
            ProtocolError: It has one already.

        """
        if self.pilot is not None:
            msg = 'The session has a pilot already'
            raise ProtocolError(ErrorCode.PILOT_TAKEN, msg)

        self.pilot = pilot
        if self.abandon is not None:
            self.abandon.cancel()
            self.abandon = None

        logger.info('Session %s piloted by %s', self.sid, pilot)
        self.tell_info()

    async def release(self) -> None:
        """Leave the session without a pilot, for a while."""
        self.pilot = None
        self.abandon = spawn(self.wait_for_pilot(), f'abandon-{ self.sid }')
        self.tell_info()

    async def wait_for_pilot(self) -> None:
        """End the session when nobody takes it back."""
        await asyncio.sleep(self.pilot_delay)
        self.abandon = None
        logger.info('Session %s abandoned', self.sid)
        await self.shut(End.ABANDONED)

    async def leave(self, cid: str) -> None:
        """
        Take note of a client gone without a word.

        Args:
            cid: The client.

        """
        if self.engine.ended:
            return

        if self.source is not None and self.source.cid == cid:
            try:
                await self.lose_source('lost')
            except ProtocolError as error:
                # It ended meanwhile, or a bug already logged
                logger.info('Session %s: %s', self.sid, error)
        if self.pilot is not None and self.pilot.cid == cid:
            await self.release()

    async def close(self) -> None:
        """End the session, a pending attempt being kept."""
        await self.act(self.engine.close)

    async def shut(self, reason: End) -> None:
        """
        End the session whatever happens, the disk being full included.

        Args:
            reason: What ends it.

        """
        try:
            await self.act(lambda: self.engine.close(reason))
        except ProtocolError as error:
            if not self.engine.ended:
                logger.error(  # ruff: ignore[logging-error-instead-of-exception]
                    'Session %s ended without its last solve: %s',
                    self.sid, error,
                )
                self.finish(reason)

    def finish(self, reason: str) -> None:
        """
        End the session without asking the engine.

        Args:
            reason: What ends it.

        """
        self.engine.demand = None
        self.engine.ended = reason
        self.log_lost()
        self.tell(Event(END_TOPIC, {'reason': reason}))

    # The source

    async def attach(
            self, source: Party, device: dict[str, Any], facelets: str,
    ) -> None:
        """
        Take a client as the source of the moves.

        Args:
            source: The client holding the cube.
            device: What it says of the cube.
            facelets: State the cube is in.

        """
        name = str(device.get('name', ''))

        def attached() -> list[Event]:
            events = self.engine.attach(source.cid, facelets, name)
            self.source = source
            self.device = device
            if not self.snapshot.get(LINK_TOPIC, {}).get('connected'):
                # What the former source said of its link is over
                self.snapshot.pop(LINK_TOPIC, None)
            self.tell_info()
            # The cube described itself before being attached: whoever
            # draws it has no other way to know how it stands
            self.tell(
                Event(FACELETS_TOPIC, {'facelets': facelets}),
                origin=source.cid,
            )
            return events

        await self.act(attached)
        logger.info('Session %s fed by %s: %s', self.sid, source, device)

    async def detach(self) -> None:
        """Go on by hand, by decision."""
        def detached() -> list[Event]:
            events = self.engine.detach()
            self.forget_source('closed')
            return events

        await self.act(detached)

    async def lose_source(
            self, reason: str, origin: str = '',
            link: dict[str, Any] | None = None,
    ) -> None:
        """
        Wait for another source, this one being gone.

        Args:
            reason: Why it is gone.
            origin: The client saying so, when one does.
            link: What it says of it.

        """
        logger.info('Session %s lost its source: %s', self.sid, reason)

        def lost() -> list[Event]:
            events = self.engine.lose_source()
            self.forget_source(reason, origin, link)
            return events

        await self.act(lost)

    def forget_source(
            self, reason: str, origin: str = '',
            link: dict[str, Any] | None = None,
    ) -> None:
        """
        Drop all that was known of the cube.

        Args:
            reason: Why it is gone.
            origin: The client saying so, when one does.
            link: What it says of it.

        """
        if self.source is None:
            return

        self.source = None
        self.device = {}
        self.snapshot = {
            topic: data for topic, data in self.snapshot.items()
            if topic not in CUBE_TOPICS
        }

        self.tell(
            Event(
                LINK_TOPIC, link or {'connected': False, 'reason': reason},
            ),
            origin=origin,
        )
        self.tell_info()

    async def feed(self, cid: str, topic: str, data: Fields) -> None:
        """
        Take what a client sees of a cube.

        Args:
            cid: The client.
            topic: What it saw.
            data: What it says of it.

        Raises:
            ProtocolError: It is not the source, or makes no sense.

        """
        if self.source is None or self.source.cid != cid:
            # Looking for a cube comes before having one
            if (
                    topic == LINK_TOPIC and self.source is None
                    and self.pilot is not None and self.pilot.cid == cid
            ):
                self.tell(Event(topic, data.data), origin=cid)
                return

            msg = 'The client is not the source of the session'
            raise ProtocolError(ErrorCode.NOT_SOURCE, msg)

        if topic == LINK_TOPIC and not data.flag('connected', default=True):
            await self.lose_source(
                data.text('reason', 'lost'), cid, data.data,
            )
            return

        if topic in {MOVE_TOPIC, HISTORY_TOPIC, ROTATION_TOPIC}:
            await self.follow(cid, topic, data)
            return

        if topic == HOLD_TOPIC:
            await self.take_hold(cid, data)
            return

        self.tell(Event(topic, data.data), origin=cid)

    async def take_hold(self, cid: str, data: Fields) -> None:
        """
        Learn how the cube is held.

        Args:
            cid: The client.
            data: What it says of it.

        Raises:
            BadRequestError: No cube can be held so.

        """
        clock = data.integer('clock', minimum=0, maximum=LATEST_CLOCK)
        hold = data.text('up') + data.text('front')
        data.flag('sure')
        if hold not in CUBE_HOLDS:
            msg = 'up and front are two adjacent faces'
            raise BadRequestError(msg)

        self.tell(Event(HOLD_TOPIC, data.data), origin=cid)
        await self.act(lambda: self.engine.take_hold(hold, clock))

    async def follow(self, cid: str, topic: str, data: Fields) -> None:
        """
        Give a move to the engine.

        Args:
            cid: The client.
            topic: Whether it is a move or a rotation.
            data: What it says of it.

        """
        arrival = time.monotonic_ns()
        clock = data.integer('clock', minimum=0)

        if topic == ROTATION_TOPIC:
            rotation = data.matching('move', CUBE_ROTATION_RE)
            await self.relay(cid, topic, data)
            await self.act(lambda: self.engine.rotation(rotation, clock))
            return

        move = data.matching('move', FACE_MOVE_RE)
        serial = (
            None if data.data.get('serial') is None
            else data.integer('serial', minimum=0)
        )

        def moved() -> list[Event]:
            self.passing = ''
            return self.engine.move(
                move, clock, serial=serial, arrival=arrival,
                history=topic == HISTORY_TOPIC,
            )

        self.passing = move
        try:
            await self.relay(cid, topic, data)
            await self.act(moved)
        finally:
            self.passing = ''

    async def relay(self, cid: str, topic: str, data: Fields) -> None:
        """
        Pass a move on, ahead of what the engine makes of it.

        Args:
            cid: The client.
            topic: What it saw.
            data: What it says of it.

        """
        self.tell(Event(topic, data.data), origin=cid)
        # The senders get their turn: whoever draws the cube does not
        # wait for the scramble to be compared
        await asyncio.sleep(0)

    # The engine, and what it demands

    async def act(self, given: Callable[[], list[Event]]) -> list[Event]:
        """
        Give the engine an input, and do all it demands.

        Args:
            given: The input.

        Returns:
            Every event it caused, already told.

        Raises:
            ProtocolError: The input is refused, or not written.

        """
        async with self.lock:
            if self.engine.ended:
                msg = 'The session is over'
                raise ProtocolError(ErrorCode.UNKNOWN_SESSION, msg)

            try:
                return await self.drive(given())
            except EngineError as error:
                raise ProtocolError(
                    error.code, str(error), error.state,
                ) from error
            except KeepingError as error:
                logger.exception('Session %s cannot write', self.sid)
                raise ProtocolError(
                    ErrorCode.STORAGE_FAILED, str(error), State.SAVING,
                ) from error
            except Exception as error:
                logger.exception('Bug in session %s', self.sid)
                if self.engine.demand is not None:
                    # Halfway through an input, nothing can be given any
                    # more: better a session ended than one stuck
                    self.finish(CRASHED)
                raise ProtocolError(
                    ErrorCode.INTERNAL, f'{ type(error).__name__ }',
                ) from error

    async def drive(self, events: list[Event]) -> list[Event]:
        """
        Tell the events of an input, and answer what it demands.

        Args:
            events: The first events.

        Returns:
            Every event, up to the next input.

        """
        played = list(events)
        self.tell(*events)

        while (demand := self.engine.demand) is not None:
            # What was just told leaves before the work starts: Python
            # runs one thread at a time, and the worker is one
            await asyncio.sleep(0)

            events = await self.answer(demand)
            played += events
            self.tell(*events)

        return played

    async def answer(self, demand: Demand) -> list[Event]:
        """
        Do what the engine may not do itself.

        Args:
            demand: What it asks for.

        Returns:
            The events that follow.

        Raises:
            KeepingError: The decision cannot be written, the attempt
                is still waiting for one.

        """
        if isinstance(demand, Draw):
            return await self.draw()

        if isinstance(demand, Keep):
            if demand.result.reasons:
                # At home, they accuse the cube or this code, not the
                # solver
                logger.warning(
                    'Session %s, attempt %d: %s',
                    self.sid, demand.result.counter,
                    ', '.join(demand.result.reasons),
                )
            kept = await self.work(lambda: self.keep(demand.result))
            return self.engine.kept(
                kept.extras,
                saved=kept.saved,
                solve=self.spell(demand.result),
                details=kept.details,
            )

        try:
            extras = await self.work(lambda: self.settle(demand))
        except KeepingError:
            self.engine.unsettled()
            raise

        return self.engine.settled(extras)

    async def work[T](self, job: Callable[[], T]) -> T:
        """
        Run a job in the worker thread.

        Args:
            job: What blocks.

        Returns:
            Its result.

        """
        return await asyncio.get_running_loop().run_in_executor(
            self.worker, job,
        )

    # What each kind of session does, the first method excepted in the
    # worker thread

    def build_engine(self) -> SessionEngine:
        """
        Build the rules of the session.

        Returns:
            The engine, not opened yet.

        """
        return SessionEngine(self.request.rules)

    async def draw(self) -> list[Event]:
        """Give the engine its next scramble, from the event loop."""
        raise NotImplementedError

    def load(self) -> None:
        """Read what the session goes on with."""
        raise NotImplementedError

    def keep(self, result: Result) -> Kept:
        """Write an attempt that just stopped."""
        raise NotImplementedError

    def settle(self, settlement: Settle) -> list[Event]:
        """Write a decision, and tell what it makes of the attempt."""
        raise NotImplementedError

    def spell(self, result: Result) -> 'SolveData | None':
        """
        Spell an attempt for its result, the way a file stores a solve.

        Args:
            result: What the attempt is worth.

        Returns:
            The solve, None for a kind that has none to show.

        """
        return result.as_save(self.date)

    def stats(self) -> dict[str, Any]:
        """Compute the payload of ``session.stats``."""
        raise NotImplementedError

    def log_lost(self) -> None:
        """Write an attempt no file has in the log."""
        raise NotImplementedError

    def solve_removed(self, path: Path) -> None:
        """
        Take note of a solve deleted by a client, from the event loop.

        Args:
            path: The file it was in.

        """

    @property
    def details(self) -> dict[str, Any]:
        """What ``session.info`` has to say of this kind only."""
        return {}

    # The clients

    @property
    def routine(self) -> dict[str, bool]:
        """What says that the session is the step of a routine."""
        return {'routine': True} if self.request.routine else {}

    def tell(self, *events: Event, origin: str = '') -> None:
        """
        Tell events to the clients, and remember what makes the state.

        Args:
            events: The events, in order.
            origin: The client they come from, which knows them already.

        """
        for topic, data in events:
            if topic == SCRAMBLE_TOPIC:
                self.date = int(time.time())
                self.snapshot.pop(PROGRESS_TOPIC, None)
            if topic in STICKY_TOPICS:
                self.snapshot[topic] = data

            self.publish(self, topic, data, origin)

    def tell_info(self) -> None:
        """Tell what the session is, and who is in it."""
        rules = self.request.rules

        self.tell(Event(INFO_TOPIC, {
            'kind': self.request.kind,
            'name': self.request.name or 'default',
            'cube_size': rules.cube_size,
            'free_play': rules.free_play,
            **self.routine,
            **self.details,
            'options': self.request.as_options,
            **self.parties,
        }))

    @property
    def parties(self) -> dict[str, Any]:
        """Who pilots the session, and who holds its cube."""
        return {
            'pilot': self.pilot and self.pilot._asdict(),
            'source': self.source and {
                **self.source._asdict(),
                'device': self.device.get('name', ''),
            },
        }

    @property
    def summary(self) -> dict[str, Any]:
        """What a client arriving late needs to know."""
        snapshot = dict(self.snapshot)
        if self.engine.cube is not None:
            cube = self.engine.cube
            if self.passing:
                # Told before this client came, it would miss it
                cube = FollowedCube(cube.facelets)
                cube.follow(self.passing)
            snapshot[FACELETS_TOPIC] = {
                **snapshot.get(FACELETS_TOPIC, {}),
                'facelets': cube.facelets,
            }

        return {
            'sid': self.sid, 'src': self.request.kind, 'snapshot': snapshot,
        }
