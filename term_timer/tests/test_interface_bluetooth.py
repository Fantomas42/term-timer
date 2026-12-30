"""Tests for the connection of a cube to what listens to it."""
import asyncio
import unittest
from collections.abc import Callable
from datetime import UTC
from datetime import datetime
from typing import TYPE_CHECKING
from typing import Any
from typing import cast
from unittest.mock import AsyncMock
from unittest.mock import Mock
from unittest.mock import patch

from cubing_algs.vcube import VCube

from term_timer.bluetooth.annotations import DisconnectEventDict
from term_timer.bluetooth.annotations import EventDict
from term_timer.bluetooth.annotations import GyroConfigEventDict
from term_timer.bluetooth.annotations import HardwareEventNameOnlyDict
from term_timer.bluetooth.interface import BluetoothInterface
from term_timer.client.cube import CubeSource
from term_timer.config import CubeDevice
from term_timer.exceptions import CubeNotFoundError
from term_timer.interface.bluetooth import Bluetooth
from term_timer.tests.doubles import FakeBluetoothClient
from term_timer.tests.doubles import FakeBluetoothInterface
from term_timer.tests.doubles import wait_until

if TYPE_CHECKING:
    from bleak import BleakClient

EventQueue = asyncio.Queue[list[EventDict] | None]


def build_host() -> CubeSource:
    """
    Build what a cube is connected to, its connection being open.

    Mirrors what bluetooth_connect() wires up in production: a real
    asyncio.Queue, a solved cube and a truthy interface stub.

    Returns:
        The host.

    """
    host = CubeSource()
    host.bluetooth_queue = asyncio.Queue()
    host.meet(VCube(size=3).state)
    host.bluetooth_interface = FakeBluetoothInterface()  # type: ignore[assignment]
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

    async def test_gyroscope_of_the_cube(self) -> None:
        """The cube decides of its gyroscope, unless the command does."""
        for configured, asked, wanted in (
                (True, None, True), (False, None, False),
                (True, False, False), (False, True, True),
        ):
            with self.subTest(configured=configured, asked=asked):
                interface = FakeBluetoothInterface()
                enter = AsyncMock(side_effect=CubeNotFoundError)
                interface.__aenter__ = enter  # type: ignore[attr-defined]
                interface.__aexit__ = AsyncMock()  # type: ignore[attr-defined]
                device = CubeDevice(
                    label='gan12', address='00:11',
                    use_gyroscope=configured,
                )
                with patch(
                        'term_timer.interface.bluetooth.BluetoothInterface',
                        return_value=interface,
                ):
                    await CubeSource().connect(device, use_gyroscope=asked)
                self.assertIs(
                    enter.call_args.kwargs['use_gyroscope'], wanted,
                )

    async def test_display_name_does_not_filter_the_scan(self) -> None:
        """A cube named in the configuration is not looked up by name."""
        device = CubeDevice(
            label='gan12',
            name='GAN 12 ui FreePlay',
        )

        arguments = await self.scan_arguments(device)

        self.assertIsNone(arguments[0])

    async def test_cube_found(self) -> None:
        """The cube a scan finds is the one connected to."""
        host = build_host()
        host.bluetooth_device = CubeDevice()
        interface = FakeBluetoothInterface()
        interface.scan_timeout = 0  # type: ignore[attr-defined]
        interface.scan = AsyncMock(  # type: ignore[attr-defined]
            return_value=Mock(address='AA:BB'),
        )
        with patch(
                'term_timer.interface.bluetooth.BluetoothInterface',
                return_value=interface,
        ):
            _, address = await host.bluetooth_find(asyncio.Queue())
        self.assertEqual(address, 'AA:BB')

    async def test_silent_cube(self) -> None:
        """A cube that says nothing of itself is given up."""
        host = build_host()
        interface = FakeBluetoothInterface()
        interface.__aenter__ = AsyncMock()  # type: ignore[attr-defined]
        interface.send_init_commands = AsyncMock()  # type: ignore[attr-defined]
        with (
                patch.object(
                    host, 'bluetooth_find',
                    AsyncMock(return_value=(interface, 'AA')),
                ),
                patch(
                    'term_timer.interface.bluetooth.asyncio.gather',
                    side_effect=TimeoutError,
                ),
                patch('term_timer.interface.bluetooth.SCREEN') as screen,
        ):
            self.assertFalse(await host.bluetooth_connect(CubeDevice()))
        plain = screen.present.call_args.args[1]
        self.assertIn('could not be initialized', ' '.join(plain()))

    async def test_what_a_cube_says(self) -> None:
        """Its serial and its date are kept, from any cube."""
        host = build_host()
        for event in (
                {'event': 'hardware', 'product_date': '2024-01-02'},
                {'event': 'hardware', 'serial': 'S1'},
        ):
            host.handle_hardware_event(cast('EventDict', event))
        self.assertEqual(host.bluetooth_hardware['product_date'], '2024-01-02')
        self.assertEqual(host.bluetooth_hardware['serial'], 'S1')

        host.bluetooth_interface = None
        self.assertEqual(host.bluetooth_name, '')
        with self.assertRaises(NotImplementedError):
            await Bluetooth.bluetooth_consumer(host)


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
    def start_consumer(host: CubeSource) -> asyncio.Task[None]:
        """
        Run the Bluetooth consumer of a host, parked on its queue.

        Args:
            host: CubeSource whose consumer is started.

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
    """A cube gone is told once, whatever tells it."""

    def setUp(self) -> None:
        """Patch sound playback for each test."""
        sound_patcher = patch(
            'term_timer.interface.sounds.SoundPlayer.post',
        )
        sound_patcher.start()
        self.addCleanup(sound_patcher.stop)

    @staticmethod
    def start_consumer(host: CubeSource) -> asyncio.Task[None]:
        """
        Run the Bluetooth consumer of a host, parked on its queue.

        Args:
            host: CubeSource whose consumer is started.

        Returns:
            The consumer task, referenced by the host as in production.

        """
        consumer = asyncio.create_task(host.bluetooth_consumer())
        host.bluetooth_consumer_ref = consumer
        return consumer

    async def check(self, tell: Callable[[EventQueue], None]) -> None:
        """
        Check that the cube is known to be gone, its consumer over.

        Args:
            tell: What says so, given the queue of the cube.

        """
        host = build_host()
        lost = Mock()
        host.lost = lost
        consumer = self.start_consumer(host)

        tell(cast('EventQueue', host.bluetooth_queue))

        await asyncio.wait_for(consumer, timeout=1.0)
        lost.assert_called_once_with()
        self.assertFalse(host.connected)

    async def test_announced(self) -> None:
        """The cube says that it leaves."""
        await self.check(
            lambda queue: queue.put_nowait(make_disconnect_event()),
        )

    async def test_link_dropped(self) -> None:
        """The cube goes out of range, and says nothing."""
        await self.check(
            lambda queue: BluetoothInterface(queue).handle_disconnection(
                cast('BleakClient', None),
            ),
        )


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
                  CubeSource, RecordingBluetoothInterface,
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

    async def test_state_told_with_the_hardware(self) -> None:
        """A cube saying all at once is aligned at once."""
        _host, interface, queue = self.build(use_gyroscope=False)

        event = make_gen4_hardware_event()
        cast('dict[str, Any]', event[0]).update(
            gyroscope_enabled=True, gyroscope_ready=True,
        )
        await queue.put(event)
        await wait_until(lambda: bool(interface.commands))

        self.assertEqual(interface.commands, ['REQUEST_DISABLE_GYRO'])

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
