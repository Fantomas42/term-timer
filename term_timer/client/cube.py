"""The cube of a client: it is seen here, and judged by the daemon."""
import logging
from collections.abc import Awaitable
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from typing import Any

from cubing_algs.algorithm import Algorithm
from cubing_algs.vcube import VCube

from term_timer.bluetooth.annotations import EventDict
from term_timer.bluetooth.gyroscope import RotationDetector
from term_timer.bluetooth.replay import ReplayPayload
from term_timer.client.connection import DaemonGoneError
from term_timer.config import CubeDevice
from term_timer.engine.cube import FollowedCube
from term_timer.interface.bluetooth import Bluetooth
from term_timer.interface.console import Console
from term_timer.interface.state import State
from term_timer.interface.terminal import Terminal
from term_timer.panic import beat
from term_timer.protocol.frames import LINK_TOPIC
from term_timer.protocol.frames import ROTATION_TOPIC
from term_timer.publisher import CUBE_TOPICS

logger = logging.getLogger(__name__)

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


class CubeSource(State, Terminal, Console, Bluetooth):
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

        # What to do when it is gone without being asked to
        self.lost: Callable[[], None] = lambda: None
        # Whether it was looked for already, found or not
        self.sought = False
        self.free_play = False
        self.send: Sender | None = None
        self.followed: FollowedCube | None = None
        # Last event of the topics describing the cube, for a daemon
        # that comes later
        self.described: dict[str, dict[str, Any]] = {}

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
            return self.connected

        await self.bluetooth_disconnect()
        self.followed = None

        return False

    async def describe(self) -> None:
        """Say all there is to know of the cube."""
        await self.tell(LINK_TOPIC, {'connected': True, 'reason': 'opened'})
        for topic, data in self.described.items():
            await self.tell(topic, data)

    async def tell(self, topic: str, data: dict[str, Any]) -> None:
        """
        Send something, unless nobody listens.

        A daemon gone is noticed by whoever talks to it, the cube is
        followed all the same.

        Args:
            topic: What it is.
            data: What there is to say of it.

        """
        if self.send is not None:
            with suppress(DaemonGoneError):
                await self.send(topic, **data)

    async def bluetooth_consumer(self) -> None:
        """Follow the cube, and send all it says."""
        if self.bluetooth_queue is None:
            return

        detector = RotationDetector(self.bluetooth_device.rotation_threshold)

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

                await self.take(event, detector)

    async def take(
            self, event: EventDict, detector: RotationDetector,
    ) -> None:
        """
        Take an event of the cube.

        Args:
            event: The event.
            detector: What finds the rotations in the gyroscope.

        """
        name = event['event']
        topic = CUBE_TOPICS.get(name)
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

        await self.tell(topic, data)

        if name == 'gyro':
            found = detector.process_gyro_event(data['quaternion'])
            if found and self.connected:
                await self.tell(ROTATION_TOPIC, {
                    'move': found['rotation'],
                    'clock': data['clock'],
                    'timestamp': data['timestamp'],
                })
        elif name == 'hardware':
            self.described[topic] = data
            self.handle_hardware_event(event)
            await self.reconcile_gyroscope_state()
        elif name == 'gyro-config':
            self.described[topic] = data
            await self.handle_gyroscope_config_event(event)
        elif name == 'battery':
            self.described[topic] = data
            self.bluetooth_hardware['battery_level'] = data['level']
            self.bluetooth_hardware['battery_state'] = data['charging_state']
        elif name == 'facelets' and not self.facelets_received_event.is_set():
            self.meet(data['facelets'])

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

    async def lend(self, trainer: Bluetooth) -> None:
        """
        Give the connection to a command that decides by itself.

        Args:
            trainer: What takes the cube.

        """
        self.send = None
        # What was received is followed first
        await self.stop_bluetooth_consumer()
        if self.followed is None:
            return

        self.bluetooth_cube = VCube(self.followed.facelets, size=3)
        self.bluetooth_cube_orientations = Algorithm()
        await self.bluetooth_handoff(trainer)

    async def take_back(self, trainer: Bluetooth) -> None:
        """
        Get the connection back, and the state of the cube with it.

        Args:
            trainer: What had the cube.

        """
        await trainer.stop_bluetooth_consumer()
        self.followed = None
        cube = trainer.bluetooth_cube
        if cube is None or self.bluetooth_lost_event.is_set():
            return

        await trainer.bluetooth_handoff(self)
        # It turned the whole cube along with the solver: turned back,
        # it is as the cube sees itself
        cube = cube.copy()
        cube.rotate(trainer.bluetooth_cube_orientations)
        self.followed = FollowedCube(cube.state)

    async def leave(self) -> None:
        """Let the cube go."""
        self.send = None
        await self.bluetooth_disconnect()
        self.followed = None
