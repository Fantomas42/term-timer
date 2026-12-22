"""Tests for the connection of a cube to what listens to it."""
import asyncio
import logging
import unittest
from datetime import UTC
from datetime import datetime
from typing import TYPE_CHECKING
from typing import Any
from typing import cast
from unittest.mock import AsyncMock
from unittest.mock import patch

from cubing_algs.vcube import VCube

from term_timer.bluetooth.annotations import BatteryEventDict
from term_timer.bluetooth.annotations import DisconnectEventDict
from term_timer.bluetooth.annotations import EventDict
from term_timer.bluetooth.annotations import GyroConfigEventDict
from term_timer.bluetooth.annotations import HardwareEventNameOnlyDict
from term_timer.bluetooth.interface import BluetoothInterface
from term_timer.config import CubeDevice
from term_timer.exceptions import CubeDisconnectedError
from term_timer.exceptions import CubeNotFoundError
from term_timer.interface import SolveInterface
from term_timer.logger import spawn
from term_timer.tests.test_trainer_bluetooth import FakeBluetoothClient
from term_timer.tests.test_trainer_bluetooth import FakeBluetoothInterface
from term_timer.tests.test_trainer_bluetooth import wait_until

if TYPE_CHECKING:
    from bleak import BleakClient


def build_host() -> SolveInterface:
    """
    Build what a cube is connected to, its connection being open.

    Mirrors what bluetooth_connect() wires up in production: a real
    asyncio.Queue, a solved BT cube and a truthy interface stub.

    Returns:
        The host.

    """
    host = SolveInterface()
    host.orientation_faces = 'UF'

    host.bluetooth_queue = asyncio.Queue()
    host.bluetooth_cube = VCube(size=3)
    host.bluetooth_interface = FakeBluetoothInterface()  # type: ignore[assignment]
    host.facelets_received_event.set()
    host.hardware_received_event.set()

    return host


class TestBluetoothScanFilter(unittest.IsolatedAsyncioTestCase):
    """What narrows the scan looking for a cube to connect to."""

    def setUp(self) -> None:
        """Patch sound playback so the failed connection stays silent."""
        sound_patcher = patch(
            'term_timer.interface.sounds.SoundPlayer.post',
        )
        sound_patcher.start()
        self.addCleanup(sound_patcher.stop)

    @staticmethod
    async def scan_arguments(device: CubeDevice) -> tuple[Any, ...]:
        """
        Connect to a cube left to be scanned, reporting the scan call.

        Args:
            device: Cube to connect to, carrying no address.

        Returns:
            The positional arguments the scan was called with.

        """
        host = build_host()
        interface = FakeBluetoothInterface()
        interface.scan_timeout = 0  # type: ignore[attr-defined]
        scan_mock = AsyncMock(return_value=None)
        interface.scan = scan_mock  # type: ignore[attr-defined]
        # Finding nothing is enough, the scan call is what is watched
        interface.__aenter__ = AsyncMock(  # type: ignore[attr-defined]
            side_effect=CubeNotFoundError,
        )

        with patch(
                'term_timer.interface.bluetooth.BluetoothInterface',
                return_value=interface,
        ):
            await host.bluetooth_connect(device)

        return cast('tuple[Any, ...]', scan_mock.call_args.args)

    async def test_connection_warms_up_the_sound_player(self) -> None:
        """The audio device is loaded while the cube is being reached."""
        with patch(
                'term_timer.interface.sounds.SoundPlayer.warm_up',
        ) as warm_up:
            await self.scan_arguments(CubeDevice(label='gan12'))

        warm_up.assert_called_once_with()

    async def test_display_name_does_not_filter_the_scan(self) -> None:
        """A cube named in the configuration is not looked up by name."""
        device = CubeDevice(
            label='gan12',
            name='GAN 12 ui FreePlay',
        )

        arguments = await self.scan_arguments(device)

        self.assertIsNone(arguments[0])


class TestBluetoothDisconnect(unittest.IsolatedAsyncioTestCase):
    """Stopping the Bluetooth consumer whatever the state of the link."""

    def setUp(self) -> None:
        """Patch sound playback for each test."""
        sound_patcher = patch(
            'term_timer.interface.sounds.SoundPlayer.post',
        )
        sound_patcher.start()
        self.addCleanup(sound_patcher.stop)

    @staticmethod
    def start_consumer(host: SolveInterface) -> asyncio.Task[None]:
        """
        Run the Bluetooth consumer of a host, parked on its queue.

        Args:
            host: SolveInterface whose consumer is started.

        Returns:
            The consumer task, referenced by the host as in production.

        """
        consumer = asyncio.create_task(host.bluetooth_consumer())
        host.bluetooth_consumer_ref = consumer
        return consumer

    @staticmethod
    def disconnect_interface() -> FakeBluetoothInterface:
        """
        Build a Bluetooth interface whose link is already down.

        The client is a fresh instance, its state being set on it and
        not on the class shared by every other test.

        Returns:
            The interface, reporting a disconnected client.

        """
        interface = FakeBluetoothInterface()
        client = FakeBluetoothClient()
        client.is_connected = False
        interface.client = client

        return interface

    async def test_disconnect_stops_consumer_when_link_is_down(self) -> None:
        """A cube gone before the exit does not hold the application."""
        host = build_host()
        host.bluetooth_interface = self.disconnect_interface()  # type: ignore[assignment]
        consumer = self.start_consumer(host)
        await asyncio.sleep(0)

        await asyncio.wait_for(host.bluetooth_disconnect(), timeout=1.0)

        self.assertTrue(consumer.done())

    async def test_disconnect_stops_consumer_when_connected(self) -> None:
        """The normal exit still stops the consumer."""
        host = build_host()
        exit_mock = AsyncMock()
        host.bluetooth_interface.__aexit__ = (  # type: ignore[method-assign,union-attr]
            exit_mock
        )
        consumer = self.start_consumer(host)
        await asyncio.sleep(0)

        await asyncio.wait_for(host.bluetooth_disconnect(), timeout=1.0)

        self.assertTrue(consumer.done())
        exit_mock.assert_awaited_once()

    async def test_disconnect_cancels_a_consumer_that_does_not_stop(
            self,
    ) -> None:
        """A consumer deaf to the sentinel is cancelled, not awaited."""
        host = build_host()
        host.bluetooth_interface = self.disconnect_interface()  # type: ignore[assignment]
        deaf: asyncio.Task[None] = asyncio.create_task(asyncio.sleep(3600))
        host.bluetooth_consumer_ref = deaf

        with patch(
                'term_timer.interface.bluetooth.'
                'BLUETOOTH_CONSUMER_STOP_TIMEOUT',
                0.01,
        ):
            await asyncio.wait_for(host.bluetooth_disconnect(), timeout=1.0)

        self.assertTrue(deaf.cancelled())

    async def test_disconnect_leaves_no_sentinel_behind(self) -> None:
        """
        A normal exit posts one sentinel, and it is the consumer's.

        The interface exit used to post one of its own, so a plain
        session exit left a second one in the queue.
        """
        host = build_host()
        host.bluetooth_interface.__aexit__ = AsyncMock()  # type: ignore[method-assign,union-attr]
        consumer = self.start_consumer(host)
        await asyncio.sleep(0)

        await asyncio.wait_for(host.bluetooth_disconnect(), timeout=1.0)

        self.assertTrue(consumer.done())
        queue = cast(
            'asyncio.Queue[list[EventDict] | None]', host.bluetooth_queue,
        )
        self.assertTrue(queue.empty())


def make_battery_event(level: int) -> list[EventDict]:
    """
    Build a BT queue payload for a battery report.

    A state free event: whatever the host is doing, consuming it is
    visible on bluetooth_hardware and nowhere else.

    Args:
        level: Battery percentage carried by the event.

    Returns:
        A one-element list ready to put into host.bluetooth_queue.

    """
    event: BatteryEventDict = {
        'event': 'battery',
        'clock': 0,
        'timestamp': datetime.now(tz=UTC),
        'level': level,
        'charging_state': 0,
    }
    result: list[EventDict] = [event]
    return result


class TestBluetoothHandoff(unittest.IsolatedAsyncioTestCase):
    """Passing a live connection from one session to the next."""

    logger_name = 'term_timer.interface.bluetooth'

    def setUp(self) -> None:
        """Patch sound playback for each test."""
        sound_patcher = patch(
            'term_timer.interface.sounds.SoundPlayer.post',
        )
        sound_patcher.start()
        self.addCleanup(sound_patcher.stop)

    @staticmethod
    def start_consumer(host: SolveInterface) -> asyncio.Task[None]:
        """
        Run the Bluetooth consumer of a host, parked on its queue.

        Args:
            host: SolveInterface whose consumer is started.

        Returns:
            The consumer task, referenced by the host as in production.

        """
        consumer = asyncio.create_task(host.bluetooth_consumer())
        host.bluetooth_consumer_ref = consumer
        return consumer

    async def assert_target_consumes(self, target: SolveInterface) -> None:
        """
        Check that the consumer of the target is alive and draining.

        Args:
            target: The instance the connection was handed off to.

        """
        consumer = target.bluetooth_consumer_ref
        self.assertIsNotNone(consumer)
        self.assertFalse(cast('asyncio.Task[None]', consumer).done())

        queue = cast(
            'asyncio.Queue[list[EventDict] | None]', target.bluetooth_queue,
        )
        await queue.put(make_battery_event(42))
        await wait_until(lambda: target.bluetooth_hardware.get(
            'battery_level',
        ) == 42)

        await asyncio.wait_for(
            target.stop_bluetooth_consumer(), timeout=1.0,
        )

    async def test_handoff_stops_the_consumer_and_starts_the_next(
            self,
    ) -> None:
        """The living consumer is stopped, the target one takes over."""
        source = build_host()
        target = build_host()
        consumer = self.start_consumer(source)
        await asyncio.sleep(0)

        await asyncio.wait_for(source.bluetooth_handoff(target), timeout=1.0)

        self.assertTrue(consumer.done())
        self.assertIsNone(source.bluetooth_consumer_ref)
        await self.assert_target_consumes(target)

    async def test_handoff_posts_nothing_for_a_dead_consumer(self) -> None:
        """
        A consumer that died before the handoff gets no sentinel.

        It would never read it: the sentinel stayed in the queue and the
        consumer started on the target read it at once and stopped, the
        cube events piling up in a queue nobody drained any more.
        """
        source = build_host()
        target = build_host()
        consumer = self.start_consumer(source)
        queue = cast(
            'asyncio.Queue[list[EventDict] | None]', source.bluetooth_queue,
        )
        await queue.put(None)
        await consumer

        with self.assertLogs(self.logger_name, level='WARNING') as logs:
            await asyncio.wait_for(
                source.bluetooth_handoff(target), timeout=1.0,
            )

        self.assertIn('already stopped', logs.output[0])
        self.assertTrue(queue.empty())
        await self.assert_target_consumes(target)

    async def test_handoff_takes_its_sentinel_back_from_a_deaf_consumer(
            self,
    ) -> None:
        """
        A consumer cancelled on timeout never read the sentinel.

        Left in the queue it is the very same orphan, one turn later:
        the consumer of the target would read it and stop.
        """
        source = build_host()
        target = build_host()
        deaf: asyncio.Task[None] = asyncio.create_task(asyncio.sleep(3600))
        source.bluetooth_consumer_ref = deaf

        with patch(
                'term_timer.interface.bluetooth.'
                'BLUETOOTH_CONSUMER_STOP_TIMEOUT',
                0.01,
        ), self.assertLogs(self.logger_name, level='WARNING') as logs:
            await asyncio.wait_for(
                source.bluetooth_handoff(target), timeout=1.0,
            )

        self.assertTrue(deaf.cancelled())
        self.assertIn('did not stop', logs.output[0])
        await self.assert_target_consumes(target)

    async def test_handoff_keeps_the_events_of_a_deaf_consumer(self) -> None:
        """Taking the sentinel back does not drop the cube events."""
        source = build_host()
        target = build_host()
        deaf: asyncio.Task[None] = asyncio.create_task(asyncio.sleep(3600))
        source.bluetooth_consumer_ref = deaf
        queue = cast(
            'asyncio.Queue[list[EventDict] | None]', source.bluetooth_queue,
        )
        await queue.put(make_battery_event(17))

        with patch(
                'term_timer.interface.bluetooth.'
                'BLUETOOTH_CONSUMER_STOP_TIMEOUT',
                0.01,
        ):
            await asyncio.wait_for(
                source.bluetooth_handoff(target), timeout=1.0,
            )

        await wait_until(lambda: target.bluetooth_hardware.get(
            'battery_level',
        ) == 17)
        self.assertEqual(target.bluetooth_hardware['battery_level'], 17)

        await asyncio.wait_for(
            target.stop_bluetooth_consumer(), timeout=1.0,
        )


def make_disconnect_event() -> list[EventDict]:
    """
    Build a BT queue payload for a cube announcing its disconnection.

    Returns:
        A one-element list ready to put into host.bluetooth_queue.

    """
    event: DisconnectEventDict = {
        'event': 'disconnect',
        'clock': 0,
        'timestamp': datetime.now(tz=UTC),
    }
    result: list[EventDict] = [event]
    return result


class TestBluetoothDisconnectEvent(unittest.IsolatedAsyncioTestCase):
    """A cube announcing its own disconnection ends the session."""

    def setUp(self) -> None:
        """Patch sound playback for each test."""
        sound_patcher = patch(
            'term_timer.interface.sounds.SoundPlayer.post',
        )
        sound_patcher.start()
        self.addCleanup(sound_patcher.stop)

    @staticmethod
    def start_consumer(host: SolveInterface) -> asyncio.Task[None]:
        """
        Run the Bluetooth consumer of a host, parked on its queue.

        Args:
            host: SolveInterface whose consumer is started.

        Returns:
            The consumer task, referenced by the host as in production.

        """
        consumer = asyncio.create_task(host.bluetooth_consumer())
        host.bluetooth_consumer_ref = consumer
        return consumer

    async def test_disconnect_event_stops_the_consumer(self) -> None:
        """Nothing more will come, the consumer does not wait for it."""
        host = build_host()
        consumer = self.start_consumer(host)
        queue = cast(
            'asyncio.Queue[list[EventDict] | None]', host.bluetooth_queue,
        )

        await queue.put(make_disconnect_event())

        await asyncio.wait_for(consumer, timeout=1.0)
        self.assertTrue(host.bluetooth_lost_event.is_set())

    async def test_a_lost_link_ends_the_session_too(self) -> None:
        """
        A link dropping reaches the session, through the same path.

        The interface posts on the queue the consumer is parked on, so
        the cube going out of range ends the session exactly as the cube
        announcing itself does. This is the join between the two, the
        rest of the chain being the same from here on.
        """
        host = build_host()
        consumer = self.start_consumer(host)
        queue = cast(
            'asyncio.Queue[list[EventDict] | None]', host.bluetooth_queue,
        )
        interface = BluetoothInterface(queue)
        waiting: asyncio.Task[object] = spawn(
            asyncio.sleep(3600), 'getch-scrambled',
        )

        interface.handle_disconnection(cast('BleakClient', None))

        with self.assertRaises(CubeDisconnectedError):
            await asyncio.wait_for(
                host.wait_control([waiting]), timeout=1.0,
            )

        await asyncio.wait_for(consumer, timeout=1.0)
        self.assertTrue(host.bluetooth_lost_event.is_set())
        self.assertTrue(waiting.cancelled())

    async def test_disconnect_event_ends_the_waiting_phase(self) -> None:
        """The phase waiting for a move it will never get gives up."""
        host = build_host()
        self.start_consumer(host)
        queue = cast(
            'asyncio.Queue[list[EventDict] | None]', host.bluetooth_queue,
        )
        waiting: asyncio.Task[object] = spawn(
            asyncio.sleep(3600), 'getch-scrambled',
        )

        await queue.put(make_disconnect_event())

        with self.assertRaises(CubeDisconnectedError):
            await asyncio.wait_for(
                host.wait_control([waiting]), timeout=1.0,
            )
        self.assertTrue(waiting.cancelled())

    async def test_unhandled_event_is_logged(self) -> None:
        """An event no branch claims leaves a trace and nothing else."""
        host = build_host()
        consumer = self.start_consumer(host)
        queue = cast(
            'asyncio.Queue[list[EventDict] | None]', host.bluetooth_queue,
        )
        reset: list[EventDict] = [
            cast('EventDict', {
                'event': 'reset',
                'clock': 0,
                'timestamp': datetime.now(tz=UTC),
            }),
        ]

        with self.assertLogs(
                'term_timer.interface.bluetooth', logging.DEBUG,
        ) as captured:
            await queue.put(reset)
            await wait_until(queue.empty)

        self.assertIn('Unhandled event reset', captured.output[0])
        self.assertFalse(consumer.done())

        consumer.cancel()

    async def test_disconnect_event_ends_a_running_phase(self) -> None:
        """The phase under way gives up."""
        host = build_host()
        self.start_consumer(host)
        queue = cast(
            'asyncio.Queue[list[EventDict] | None]', host.bluetooth_queue,
        )

        async def getch_silent(*_: object) -> str:
            await asyncio.sleep(3600)
            return ''

        with patch.object(host, 'getch', side_effect=getch_silent):
            run_task = asyncio.create_task(host.scramble_solve())
            await wait_until(lambda: host.state == 'scrambling')

            await queue.put(make_disconnect_event())

            with self.assertRaises(CubeDisconnectedError):
                await asyncio.wait_for(run_task, timeout=2.0)


class FakeGyroscopeDriver:
    """Driver stub carrying only what the reconciliation reads."""

    def __init__(self, *, use_gyroscope: bool,
                 gyroscope_controllable: bool = True) -> None:
        """
        Store the preference and the capability of the driver.

        Args:
            use_gyroscope: Whether the gyroscope data is wanted.
            gyroscope_controllable: Whether the cube takes a
                gyroscope command at all.

        """
        self.use_gyroscope = use_gyroscope
        self.gyroscope_controllable = gyroscope_controllable


class RecordingBluetoothInterface(FakeBluetoothInterface):
    """Bluetooth interface stub recording the commands it is sent."""

    def __init__(self, *, use_gyroscope: bool,
                 gyroscope_controllable: bool = True) -> None:
        """
        Build an interface exposing a driver and an empty command log.

        Args:
            use_gyroscope: Preference carried by the fake driver.
            gyroscope_controllable: Capability carried by the fake
                driver.

        """
        self.client = FakeBluetoothClient()
        self.driver = FakeGyroscopeDriver(  # type: ignore[assignment]
            use_gyroscope=use_gyroscope,
            gyroscope_controllable=gyroscope_controllable,
        )
        self.commands: list[str] = []

    async def send_command(self, command: str) -> None:
        """
        Record the command instead of writing it on the link.

        Args:
            command: Command name the reconciliation sends.

        """
        self.commands.append(command)


def make_gen4_hardware_event() -> list[EventDict]:
    """
    Build the hardware event of a Gen4 cube.

    It carries the name and nothing about the state of the gyroscope:
    that one comes later, in its own message.

    Returns:
        A one-element list ready to put into the queue.

    """
    event: HardwareEventNameOnlyDict = {
        'event': 'hardware',
        'clock': 0,
        'timestamp': datetime.now(tz=UTC),
        'hardware_name': 'GANi4',
    }
    result: list[EventDict] = [event]
    return result


def make_gyro_config_event(*, enabled: bool) -> list[EventDict]:
    """
    Build the gyroscope configuration event a cube reports.

    Args:
        enabled: Whether the cube says its gyroscope streams.

    Returns:
        A one-element list ready to put into the queue.

    """
    event: GyroConfigEventDict = {
        'event': 'gyro-config',
        'clock': 0,
        'timestamp': datetime.now(tz=UTC),
        'gyroscope_enabled': enabled,
        'gyroscope_ready': True,
    }
    result: list[EventDict] = [event]
    return result


class TestGyroscopeReconciliation(unittest.IsolatedAsyncioTestCase):
    """Aligning the cube gyroscope with the configured preference."""

    def setUp(self) -> None:
        """Patch sound playback for each test."""
        sound_patcher = patch(
            'term_timer.interface.sounds.SoundPlayer.post',
        )
        sound_patcher.start()
        self.addCleanup(sound_patcher.stop)

    def build(self, *, use_gyroscope: bool,
              gyroscope_controllable: bool = True) -> tuple[
                  SolveInterface, RecordingBluetoothInterface,
                  'asyncio.Queue[list[EventDict] | None]',
    ]:
        """
        Build a host whose consumer runs against a recording interface.

        Args:
            use_gyroscope: Preference carried by the fake driver.
            gyroscope_controllable: Capability carried by the fake
                driver.

        Returns:
            The host, its interface and its queue.

        """
        host = build_host()
        interface = RecordingBluetoothInterface(
            use_gyroscope=use_gyroscope,
            gyroscope_controllable=gyroscope_controllable,
        )
        host.bluetooth_interface = interface  # type: ignore[assignment]

        consumer = asyncio.create_task(host.bluetooth_consumer())
        host.bluetooth_consumer_ref = consumer
        self.addCleanup(consumer.cancel)

        queue = cast(
            'asyncio.Queue[list[EventDict] | None]', host.bluetooth_queue,
        )

        return host, interface, queue

    async def test_gen4_disables_a_gyroscope_announced_after_hardware(
            self,
    ) -> None:
        """The Gen4 states its gyroscope once the hardware event is past."""
        _host, interface, queue = self.build(use_gyroscope=False)

        await queue.put(make_gen4_hardware_event())
        await wait_until(queue.empty)

        self.assertEqual(interface.commands, [])

        await queue.put(make_gyro_config_event(enabled=True))
        await wait_until(queue.empty)

        self.assertEqual(interface.commands, ['REQUEST_DISABLE_GYRO'])

    async def test_gyroscope_wanted_is_enabled_from_the_config_event(
            self,
    ) -> None:
        """A cube starting on a cut gyroscope is asked to stream again."""
        _host, interface, queue = self.build(use_gyroscope=True)

        await queue.put(make_gyro_config_event(enabled=False))
        await wait_until(queue.empty)

        self.assertEqual(interface.commands, ['REQUEST_ENABLE_GYRO'])

    async def test_an_aligned_state_sends_nothing(self) -> None:
        """The answer of the cube to a command does not bounce back."""
        _host, interface, queue = self.build(use_gyroscope=False)

        await queue.put(make_gyro_config_event(enabled=True))
        await wait_until(queue.empty)
        await queue.put(make_gyro_config_event(enabled=False))
        await wait_until(queue.empty)

        self.assertEqual(interface.commands, ['REQUEST_DISABLE_GYRO'])

    async def test_a_cube_taking_no_command_is_left_alone(self) -> None:
        """A V1 announcing a live gyroscope is not asked to cut it."""
        # The state disagrees with the preference, so the only thing
        # keeping the command from being written is the capability.
        _host, interface, queue = self.build(
            use_gyroscope=False,
            gyroscope_controllable=False,
        )

        await queue.put(make_gyro_config_event(enabled=True))
        await wait_until(queue.empty)

        self.assertEqual(interface.commands, [])

    async def test_the_gyroscope_state_is_kept_on_the_host(self) -> None:
        """The event feeds the hardware panel as much as the command."""
        host, _interface, queue = self.build(use_gyroscope=True)

        await queue.put(make_gyro_config_event(enabled=True))
        await wait_until(queue.empty)

        self.assertTrue(host.bluetooth_hardware['gyroscope_enabled'])
        self.assertTrue(host.bluetooth_hardware['gyroscope_ready'])
