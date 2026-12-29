"""The cube of a client: it is seen here, and judged by the daemon."""
import asyncio
import logging
from collections.abc import Awaitable
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from typing import TYPE_CHECKING
from typing import Any
from typing import Final

from term_timer.bluetooth.annotations import EventDict
from term_timer.bluetooth.gyroscope import HoldTracker
from term_timer.bluetooth.replay import ReplayPayload
from term_timer.client.connection import GoneError
from term_timer.config import CUBE_ORIENTATION
from term_timer.config import CubeDevice
from term_timer.engine.cube import FollowedCube
from term_timer.interface.bluetooth import Bluetooth
from term_timer.panic import beat
from term_timer.protocol.frames import FACELETS_TOPIC
from term_timer.protocol.frames import GYRO_TOPIC
from term_timer.protocol.frames import HISTORY_TOPIC
from term_timer.protocol.frames import HOLD_TOPIC
from term_timer.protocol.frames import LINK_TOPIC
from term_timer.protocol.frames import MOVE_TOPIC
from term_timer.protocol.frames import ROTATION_TOPIC

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation

logger = logging.getLogger(__name__)

# Topic of each event of the drivers, the loss of the link apart. An
# event absent from it goes nowhere.
EVENT_TOPICS: Final[dict[str, str]] = {
    'facelets': FACELETS_TOPIC,
    'move': MOVE_TOPIC,
    'move_history': HISTORY_TOPIC,
    'solved': 'cube.solved',
    'gyro': GYRO_TOPIC,
    'hardware': 'cube.hardware',
    'battery': 'cube.battery',
    'gyro-config': 'cube.config',
    'reset': 'cube.reset',
}

# The axis each face turns around
AXES: Final[dict[str, str]] = {
    'U': 'y', 'D': 'y', 'R': 'x', 'L': 'x', 'F': 'z', 'B': 'z',
}

Sender = Callable[..., Awaitable[None]]


def spell(event: EventDict) -> dict[str, Any]:
    """
    Spell an event of a driver for the daemon.

    Args:
        event: The event.

    Returns:
        What it carries, its dates being numbers.

    """
    return {
        name: value.timestamp() if isinstance(value, datetime) else value
        for name, value in event.items()
        if name != 'event'
    }


class CubeSource(Bluetooth):
    """
    A cube, real or replayed, whose moves go to the daemon.

    The connection and its messages are the ones of every command. What
    changes is what becomes of an event: it is sent as it is, and only
    the state of the cube is followed, to be told to a daemon that does
    not know it yet.

    The state of the attempt, told by the daemon, is what a replay waits
    for before playing on.
    """

    def __init__(self) -> None:
        """Prepare a cube, not connected."""
        super().__init__()

        self.state = ''
        self.state_event = asyncio.Event()

        # What to do when it is gone without being asked to
        self.lost: Callable[[], None] = lambda: None
        # What to do when more is known of it
        self.changed: Callable[[], None] = lambda: None
        # Whether it was looked for already, found or not
        self.sought = False
        # Whether the attempts count on it: found, and not given up since,
        # even when it is lost
        self.needed = False
        self.free_play = False
        # The usual hold, the one the session reads the moves in
        self.orientation: CubeOrientation = CUBE_ORIENTATION
        self.tracker = HoldTracker()
        self.send: Sender | None = None
        self.followed: FollowedCube | None = None
        # Last event of the topics describing the cube, for a daemon
        # that comes later
        self.described: dict[str, dict[str, Any]] = {}

    def set_state(self, state: str, clock: int) -> None:
        """
        Learn the state of the attempt.

        Args:
            state: The state, as told by the daemon.
            clock: Date of the change.

        """
        self.state = state
        logger.info(
            'Passing to state %s: %s', state.upper().ljust(10), clock,
        )
        self.state_event.set()

    @property
    def connected(self) -> bool:
        """Tell whether the cube is there, and its state known."""
        return self.followed is not None

    @property
    def device(self) -> dict[str, Any]:
        """What there is to say of the cube, its name above all."""
        interface = self.bluetooth_interface
        name = (interface and interface.client and interface.client.name) or ''

        return {'name': name, **self.bluetooth_hardware}

    async def connect(
            self,
            device: CubeDevice | None,
            *,
            replay: ReplayPayload | None = None,
            use_gyroscope: bool | None = None,
            fallback: str = 'Running in manual mode.',
    ) -> bool:
        """
        Look for the cube, as many times as needed.

        Args:
            device: The cube looked for.
            replay: What to play instead of a real one.
            use_gyroscope: Whether its gyroscope is wanted.
            fallback: What happens without it, for the messages.

        Returns:
            Whether it is there.

        """
        self.sought = True
        self.bluetooth_replay = replay
        self.bluetooth_fallback = fallback
        self.bluetooth_hardware = {}
        self.described = {}
        self.facelets_received_event.clear()
        self.hardware_received_event.clear()

        if await self.bluetooth_connect(device, use_gyroscope=use_gyroscope):
            self.needed = self.needed or self.connected
            return self.connected

        await self.bluetooth_disconnect()
        self.followed = None

        return False

    @property
    def hold(self) -> str:
        """How the cube is held, empty while the gyroscope says nothing."""
        return self.tracker.hold if HOLD_TOPIC in self.described else ''

    async def describe(self) -> None:
        """Say all there is to know of the cube."""
        await self.tell(LINK_TOPIC, {'connected': True, 'reason': 'opened'})
        for topic, data in self.described.items():
            await self.tell(topic, data)

    async def tell(self, topic: str, data: dict[str, Any]) -> None:
        """
        Send something, unless nobody listens.

        A server gone is noticed by whoever talks to it, the cube is
        followed all the same.

        Args:
            topic: What it is.
            data: What there is to say of it.

        """
        if self.send is not None:
            with suppress(GoneError):
                await self.send(topic, **data)

    async def bluetooth_consumer(self) -> None:
        """Follow the cube, and send all it says."""
        if self.bluetooth_queue is None:
            return

        self.tracker = HoldTracker(
            self.orientation, self.bluetooth_device.rotation_threshold,
        )

        while (events := await self.bluetooth_queue.get()) is not None:
            for event in events:
                beat('bluetooth-event')

                if event['event'] == 'disconnect':
                    logger.warning('The cube is gone')
                    self.followed = None
                    await self.tell(
                        LINK_TOPIC, {'connected': False, 'reason': 'lost'},
                    )
                    self.send = None
                    self.lost()
                    return

                await self.take(event)

    async def take(self, event: EventDict) -> None:
        """
        Take an event of the cube.

        Args:
            event: The event.

        """
        name = event['event']
        topic = EVENT_TOPICS.get(name)
        if topic is None:
            logger.debug('No topic for event %s', name)
            return

        data = spell(event)

        if name in {'move', 'move_history'}:
            # Followed first: what is asked while it is being sent must
            # know of it
            if self.followed is not None:
                self.followed.follow(data['move'])
            await self.tell(topic, data)
            return

        if name == 'gyro':
            await self.follow_hold(data)
            return

        await self.tell(topic, data)

        if name == 'hardware':
            self.described[topic] = data
            self.handle_hardware_event(event)
            self.changed()
            await self.reconcile_gyroscope_state()
        elif name == 'gyro-config':
            self.described[topic] = data
            await self.handle_gyroscope_config_event(event)
            self.changed()
        elif name == 'battery':
            self.described[topic] = data
            self.bluetooth_hardware['battery_level'] = data['level']
            self.bluetooth_hardware['battery_state'] = data['charging_state']
            self.changed()
        elif name == 'facelets' and not self.facelets_received_event.is_set():
            self.meet(data['facelets'])

    async def follow_hold(self, data: dict[str, Any]) -> None:
        """
        Tell a sample, the rotations it ends, and how the cube is held then.

        The sample goes with where the front is, which nobody else can tell
        from it: the tracker takes it first. A rotation is dated when it was
        done, before the sample telling it.

        Args:
            data: The sample of the gyroscope.

        """
        rotations = self.tracker.take(data['quaternion'], data['clock'])
        await self.tell(
            GYRO_TOPIC, {**data, 'yaw': round(self.tracker.yaw, 2)},
        )

        for rotation in rotations:
            if self.connected:
                await self.tell(ROTATION_TOPIC, {
                    'move': rotation.move,
                    'clock': rotation.clock,
                    'timestamp': data['timestamp'],
                })

        await self.tell_hold(data['clock'])

    async def tell_hold(self, clock: int) -> None:
        """
        Tell how the cube is held, when it is not what was told last.

        Args:
            clock: The date of what told it.

        """
        tracker = self.tracker
        hold = {
            'up': tracker.hold[0], 'front': tracker.hold[1],
            'sure': tracker.sure,
        }
        told = self.described.get(HOLD_TOPIC, {})
        if hold.items() <= told.items():
            return

        self.described[HOLD_TOPIC] = {**hold, 'clock': clock}
        self.changed()
        if self.connected:
            await self.tell(HOLD_TOPIC, self.described[HOLD_TOPIC])

    async def learn_hold(self, applied: str) -> None:
        """
        Learn how the cube is held from the moves of a scramble.

        They are read on the screen and done on the cube: when they are
        the right ones, whoever does them holds it in the usual way. Two
        axes are needed, a single one being the same from several holds.

        Args:
            applied: The moves done, all of them as expected.

        """
        moves = applied.split()
        axes = {AXES.get(move[0]) for move in moves}
        if len(axes) < 2 or None in axes:
            return

        if self.tracker.anchor(self.orientation) and self.tracker.former:
            await self.tell_hold(self.tracker.former[1])

    def meet(self, facelets: str) -> None:
        """
        Learn how the cube stands.

        Args:
            facelets: Its state.

        """
        self.followed = FollowedCube(facelets)
        if not self.followed.is_solved:
            self.unsolved_line()

        self.facelets_received_event.set()

    async def leave(self) -> None:
        """Let the cube go."""
        self.send = None
        await self.bluetooth_disconnect()
        self.followed = None
