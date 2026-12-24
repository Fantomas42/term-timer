"""Reset command for Bluetooth cube."""
from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING
from typing import cast

from term_timer.bluetooth.interface import BluetoothInterface
from term_timer.config import CubeDevice
from term_timer.constants import BLUETOOTH_RESET_CONFIRMATION_TIMEOUT
from term_timer.exceptions import CubeNotFoundError
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.notice import notice
from term_timer.interface.sounds import SOUND_PLAYER

if TYPE_CHECKING:
    from argparse import Namespace

    from term_timer.bluetooth.annotations import EventDict
    from term_timer.bluetooth.annotations import ResetEventDict
    from term_timer.bluetooth.drivers.base import Driver


async def wait_for_reset_result(
        queue: asyncio.Queue[list[EventDict] | None],
) -> int | None:
    """
    Wait for the cube's reset confirmation event.

    Returns:
        The `result` field of the `reset` event, or None if the link
        closed or no confirmation arrived before the timeout.

    """
    clock = time.monotonic()

    while True:
        remaining = (
            BLUETOOTH_RESET_CONFIRMATION_TIMEOUT
            - (time.monotonic() - clock)
        )
        if remaining <= 0:
            return None

        try:
            events = await asyncio.wait_for(queue.get(), timeout=remaining)
        except TimeoutError:
            return None

        if events is None:
            return None

        for event in events:
            if event['event'] == 'reset':
                return cast('ResetEventDict', event)['result']


async def find_address(
        bluetooth_interface: BluetoothInterface,
        cube: CubeDevice,
        filter_name: str | None,
) -> str:
    """
    Find the address of the cube, scanning when it is not known.

    Returns:
        The address, empty if the scan did not find any cube.

    """
    if cube.address:
        return cube.address

    with SCREEN.waiting(
            'Scanning for a Bluetooth cube for '
            f'{ bluetooth_interface.scan_timeout }s...',
    ):
        device = await bluetooth_interface.scan(
            filter_name,
            cube.scan_addresses,
        )

    return device.address if device else cube.address


async def reset(options: Namespace) -> int:
    """
    Reset the state of the Bluetooth cube.

    Returns:
        Exit code (0 for success, 1 if the cube could not be found, or
        for a driver confirming the reset, if it was refused or timed
        out).

    """
    queue: asyncio.Queue[list[EventDict] | None] = asyncio.Queue()
    bluetooth_interface = BluetoothInterface(queue)

    cube = options.bluetooth or CubeDevice.discovered(
        prefer_known=True,
    )
    filter_name = options.filter_name or None

    try:
        address = await find_address(bluetooth_interface, cube, filter_name)
        with SCREEN.waiting(
                f'Connecting to { cube.display_name or address }...'
                if address else 'Scanning for a Bluetooth cube...',
        ):
            await bluetooth_interface.__aenter__(
                address, use_gyroscope=False,
            )
    except CubeNotFoundError:
        SCREEN.present(*notice('bad', 'No Bluetooth cube could be found.'))
        return 1

    SCREEN.present(*notice('good', 'Cube connected, sending reset...'))

    await bluetooth_interface.send_command('REQUEST_RESET')

    driver = cast('Driver', bluetooth_interface.driver)

    if driver.confirms_reset:
        result = await wait_for_reset_result(queue)

        if not result:
            await bluetooth_interface.__aexit__(None, None, None)
            SOUND_PLAYER.solve_failed()
            SCREEN.present(*notice(
                'bad',
                'Cube did not confirm the reset.' if result is None
                else 'Cube refused the reset.',
            ))
            return 1

    SOUND_PLAYER.solve_success()

    await bluetooth_interface.__aexit__(None, None, None)

    SCREEN.present(*notice('good', 'Cube reset successfully.'))

    return 0
