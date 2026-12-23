"""Connection of a Bluetooth cube, and what it says of itself."""
import asyncio
import logging
from functools import partial
from typing import TYPE_CHECKING
from typing import cast

from term_timer.bluetooth.annotations import EventDict
from term_timer.bluetooth.annotations import GyroConfigEventDict
from term_timer.bluetooth.annotations import HardwareEventDict
from term_timer.bluetooth.annotations import HardwareEventMoyuDict
from term_timer.bluetooth.annotations import HardwareEventNameOnlyDict
from term_timer.bluetooth.annotations import HardwareEventPartialDict
from term_timer.bluetooth.annotations import (
    HardwareEventSoftwareVersionOnlyDict,
)
from term_timer.bluetooth.annotations import HardwareEventVersionOnlyDict
from term_timer.bluetooth.interface import BluetoothInterface
from term_timer.bluetooth.replay import ReplayPayload
from term_timer.bluetooth.replay import build_replay_interface
from term_timer.config import CubeDevice
from term_timer.constants import BLUETOOTH_CONSUMER_STOP_TIMEOUT
from term_timer.exceptions import CubeNotFoundError
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.cube import CubeReport
from term_timer.interface.screens.cube import draw_connected
from term_timer.interface.screens.cube import plain_connected
from term_timer.interface.screens.notice import notice
from term_timer.interface.sounds import SOUND_PLAYER
from term_timer.logger import spawn

logger = logging.getLogger(__name__)


class Bluetooth:
    """Mixin connecting a Bluetooth cube, its events being read elsewhere."""

    if TYPE_CHECKING:
        # Attributes from the class holding the cube
        state: str
        state_event: asyncio.Event
        free_play: bool

    def __init__(self) -> None:
        """Start without any cube."""
        super().__init__()

        self.bluetooth_queue: asyncio.Queue[
            list[EventDict] | None
        ] | None = None
        self.bluetooth_interface: BluetoothInterface | None = None
        self.bluetooth_consumer_ref: asyncio.Task[None] | None = None
        self.bluetooth_hardware: dict[str, str | int] = {}
        self.bluetooth_replay: ReplayPayload | None = None
        self.bluetooth_device = CubeDevice.discovered(prefer_known=True)
        # What a session does without its cube, said when none answers
        self.bluetooth_fallback = 'Running in manual mode.'

        self.facelets_received_event = asyncio.Event()
        self.hardware_received_event = asyncio.Event()

    async def bluetooth_connect(
            self,
            device: CubeDevice | None = None, *,
            use_gyroscope: bool | None = None) -> bool:
        """
        Connect to a Bluetooth cube and initialize device communication.

        Scans for or connects to a Bluetooth cube, requests initial state,
        and waits for hardware and facelet information to be received.

        Args:
            device: The cube to connect to. Defaults to the one the
                configuration designates.
            use_gyroscope: Whether the driver should use gyroscope data.
                None leaves the choice to the cube being connected.

        Returns:
            True if connection and initialization succeeded, False otherwise.

        """
        self.bluetooth_device = device or CubeDevice.resolve(None) or (
            CubeDevice.discovered(prefer_known=True)
        )

        self.bluetooth_queue = asyncio.Queue()

        # The connection sound must not wait for the audio device
        SOUND_PLAYER.warm_up()

        try:
            return await self.bluetooth_open(
                self.bluetooth_queue, use_gyroscope=use_gyroscope,
            )
        except CubeNotFoundError:
            SOUND_PLAYER.cube_not_connected()
            SCREEN.present(*notice(
                'bad',
                'No Bluetooth cube could be found. '
                f'{ self.bluetooth_fallback }'.strip(),
            ))
            return False

    async def bluetooth_open(
            self,
            queue: asyncio.Queue[list[EventDict] | None], *,
            use_gyroscope: bool | None) -> bool:
        """
        Open the link with the cube, and wait for what it says of itself.

        Args:
            queue: The queue the cube fills.
            use_gyroscope: Whether the driver should use gyroscope data,
                None to leave the choice to the cube.

        Returns:
            Whether the cube said its state and its hardware in time.

        """
        interface, address = await self.bluetooth_find(queue)

        if use_gyroscope is None:
            use_gyroscope = self.bluetooth_device.use_gyroscope

        with SCREEN.waiting(
                'Replaying a recorded solve...' if self.bluetooth_replay
                else f'Connecting to { self.bluetooth_device.display_name }...',
        ):
            await interface.__aenter__(
                address, use_gyroscope=use_gyroscope,
            )

            self.bluetooth_consumer_ref = spawn(
                self.bluetooth_consumer(),
                'bluetooth-consumer',
            )

            await interface.send_init_commands()

            try:
                await asyncio.wait_for(
                    asyncio.gather(
                        self.facelets_received_event.wait(),
                        self.hardware_received_event.wait(),
                    ),
                    timeout=10.0,
                )
            except TimeoutError:
                SOUND_PLAYER.cube_not_connected()
                SCREEN.present(*notice(
                    'bad',
                    'The cube could not be initialized properly. '
                    f'{ self.bluetooth_fallback }'.strip(),
                ))
                return False

        SOUND_PLAYER.cube_connected()
        report = self.bluetooth_report
        SCREEN.present(
            partial(draw_connected, report), partial(plain_connected, report),
        )

        return True

    async def bluetooth_find(
            self, queue: asyncio.Queue[list[EventDict] | None],
    ) -> tuple[BluetoothInterface, str]:
        """
        Find the cube to connect to, scanning when none is designated.

        Args:
            queue: The queue the cube fills.

        Returns:
            The interface to open, and the address of the cube, empty
            when none was found.

        """
        address = self.bluetooth_device.address

        if self.bluetooth_replay is not None:
            interface: BluetoothInterface = build_replay_interface(
                queue, self.bluetooth_replay, self,
            )
            self.bluetooth_interface = interface
            return interface, address

        interface = BluetoothInterface(queue)
        self.bluetooth_interface = interface

        if not address:
            with SCREEN.waiting(
                    'Scanning for a Bluetooth cube for '
                    f'{ interface.scan_timeout }s...',
            ):
                found = await interface.scan(
                    None,
                    self.bluetooth_device.scan_addresses,
                )
            if found:
                address = found.address
                self.bluetooth_device = (
                    CubeDevice.adopt(address) or self.bluetooth_device
                )

        return interface, address

    async def bluetooth_consumer(self) -> None:
        """
        Read the queue the cube fills, up to its sentinel.

        Raises:
            NotImplementedError: What becomes of an event belongs to the
                class holding the cube.

        """
        raise NotImplementedError

    async def bluetooth_disconnect(self) -> None:
        """
        Disconnect from the Bluetooth cube if connected.

        The consumer is stopped whatever the state of the link: the
        sentinel is posted here and not only by the interface exit,
        which never runs when the cube is already gone.

        """
        if (
                self.bluetooth_interface
                and self.bluetooth_interface.client
                and self.bluetooth_interface.client.is_connected
        ):
            SOUND_PLAYER.cube_disconnected()
            SCREEN.present(*notice(
                'none', f'{ self.bluetooth_label } disconnecting...',
            ))
            await self.bluetooth_interface.__aexit__(None, None, None)

        await self.stop_bluetooth_consumer()

    async def stop_bluetooth_consumer(self) -> None:
        """
        Stop the consumer task, the sentinel belonging to its waiter.

        Nothing is posted when there is no living consumer to read it.

        """
        consumer = self.bluetooth_consumer_ref
        self.bluetooth_consumer_ref = None

        if consumer is None or self.bluetooth_queue is None:
            return

        if consumer.done():
            logger.warning('Bluetooth consumer already stopped')
            return

        await self.bluetooth_queue.put(None)

        try:
            await asyncio.wait_for(
                consumer,
                BLUETOOTH_CONSUMER_STOP_TIMEOUT,
            )
        except TimeoutError:
            logger.warning(
                'Bluetooth consumer did not stop in %ss, cancelled',
                BLUETOOTH_CONSUMER_STOP_TIMEOUT,
            )

    @property
    def bluetooth_name(self) -> str:
        """Name the user gave to the cube, or the one it was made with."""
        if not self.bluetooth_interface or not self.bluetooth_interface.client:
            return ''

        return (
            self.bluetooth_device.name
            or self.bluetooth_interface.client.name or 'Cube'
        )

    @property
    def bluetooth_label(self) -> str:
        """The name of the cube, with its version when it is its own."""
        version = self.bluetooth_hardware.get('hardware_version')
        if version is None or self.bluetooth_device.name:
            return self.bluetooth_name

        return f'{ self.bluetooth_name } v{ version }'

    @property
    def bluetooth_battery(self) -> int | None:
        """Level of the battery, None until the cube tells it."""
        level = self.bluetooth_hardware.get('battery_level')

        return level if isinstance(level, int) else None

    @property
    def bluetooth_gyroscope(self) -> bool | None:
        """Whether the gyroscope is followed, None for a cube without one."""
        driver = self.bluetooth_interface and self.bluetooth_interface.driver
        enabled = self.bluetooth_hardware.get('gyroscope_enabled')
        if not driver or not (
                enabled or self.bluetooth_hardware.get('gyroscope_ready')
        ):
            return None

        return driver.use_gyroscope and bool(enabled)

    @property
    def bluetooth_report(self) -> CubeReport:
        """What is known of the cube, for the message welcoming it."""
        return CubeReport(
            self.bluetooth_label,
            self.bluetooth_battery,
            charging=bool(self.bluetooth_hardware.get('battery_state')),
            gyroscope=self.bluetooth_gyroscope,
        )

    @staticmethod
    def unsolved_line() -> None:
        """Warn that the cube just met is not solved."""
        SCREEN.present(*notice(
            'caution', 'Cube is not in solved state. If needed, run',
            'term-timer reset',
        ))

    def handle_hardware_event(self, event: EventDict) -> None:
        """
        Extract and store hardware info from various event types.

        Processes hardware events to extract device name, version numbers,
        production date, and serial number into bluetooth_hardware dict.

        Args:
            event: Hardware event containing device information.

        """
        if 'hardware_name' in event:
            name_event = cast(
                'HardwareEventDict | '
                'HardwareEventNameOnlyDict | '
                'HardwareEventMoyuDict',
                event,
            )
            self.bluetooth_hardware['hardware_name'] = name_event[
                'hardware_name'
            ]

        if 'hardware_version' in event:
            version_event = cast(
                'HardwareEventDict | '
                'HardwareEventVersionOnlyDict | '
                'HardwareEventMoyuDict',
                event,
            )
            self.bluetooth_hardware['hardware_version'] = version_event[
                'hardware_version'
            ]

        if 'software_version' in event:
            software_event = cast(
                'HardwareEventDict | '
                'HardwareEventSoftwareVersionOnlyDict | '
                'HardwareEventMoyuDict',
                event,
            )
            self.bluetooth_hardware['software_version'] = software_event[
                'software_version'
            ]

        if 'product_date' in event:
            date_event = cast('HardwareEventPartialDict', event)
            self.bluetooth_hardware['product_date'] = date_event['product_date']

        if 'serial' in event:
            serial_event = cast('HardwareEventMoyuDict', event)
            self.bluetooth_hardware['serial'] = serial_event['serial']

        if 'gyroscope_enabled' in event:
            gyro_enabled_event = cast(
                'HardwareEventDict | HardwareEventMoyuDict',
                event,
            )
            self.bluetooth_hardware['gyroscope_enabled'] = (
                gyro_enabled_event['gyroscope_enabled']
            )

        if 'gyroscope_ready' in event:
            gyro_ready_event = cast(
                'HardwareEventDict | HardwareEventMoyuDict',
                event,
            )
            self.bluetooth_hardware['gyroscope_ready'] = (
                gyro_ready_event['gyroscope_ready']
            )

        self.hardware_received_event.set()

    async def handle_gyroscope_config_event(self, event: EventDict) -> None:
        """
        Store the gyroscope state a cube reports, and act on it.

        The Gen4 announces its gyroscope in a message of its own,
        chained behind its build time, so the hardware event is always
        too early to reconcile on: this one is the first moment the
        state is known.

        Args:
            event: Gyroscope configuration event of the cube.

        """
        gyro_config_event = cast('GyroConfigEventDict', event)

        self.bluetooth_hardware['gyroscope_enabled'] = (
            gyro_config_event['gyroscope_enabled']
        )
        self.bluetooth_hardware['gyroscope_ready'] = (
            gyro_config_event['gyroscope_ready']
        )

        await self.reconcile_gyroscope_state()

    async def reconcile_gyroscope_state(self) -> None:
        """
        Send enable/disable gyroscope commands based on hardware state.

        Compares the user's gyroscope preference (use_gyroscope) with the
        current hardware state and sends the appropriate command to align them:
        - Enables gyroscope if wanted but disabled (and hardware supports it)
        - Disables gyroscope if not wanted but currently enabled

        A driver declaring no control over its gyroscope is left alone:
        the V1 and the V2 carry no such command, and reconciling them
        only ever produced an unknown command on every hardware event.

        """
        if not self.bluetooth_interface or not self.bluetooth_interface.driver:
            logger.debug('Gyroscope not reconciled: no driver on the link')
            return

        driver = self.bluetooth_interface.driver

        if not driver.gyroscope_controllable:
            logger.debug(
                'Gyroscope not reconciled: cube takes no gyroscope command',
            )
            return

        use_gyroscope = driver.use_gyroscope
        gyro_enabled = self.bluetooth_hardware.get('gyroscope_enabled', False)
        gyro_ready = self.bluetooth_hardware.get('gyroscope_ready', False)

        # Traced whatever the outcome: the silence of a reconciliation
        # that decides to do nothing is indistinguable from one that was
        # never called, and both look alike in a log.
        logger.debug(
            'Gyroscope reconciliation: wanted=%s enabled=%s ready=%s',
            use_gyroscope, gyro_enabled, gyro_ready,
        )

        # Enable gyroscope if wanted but not enabled (and hardware supports it)
        if use_gyroscope and gyro_ready and not gyro_enabled:
            logger.debug('Enabling gyroscope (wanted but disabled)')
            await self.bluetooth_interface.send_command('REQUEST_ENABLE_GYRO')

        # Disable gyroscope if not wanted but currently enabled
        elif not use_gyroscope and gyro_enabled:
            logger.debug('Disabling gyroscope (not wanted but enabled)')
            await self.bluetooth_interface.send_command(
                'REQUEST_DISABLE_GYRO',
            )
