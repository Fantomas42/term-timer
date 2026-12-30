"""Tests for the reset command."""
from __future__ import annotations

import unittest
from argparse import Namespace
from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from io import StringIO
from typing import TYPE_CHECKING
from typing import Self
from unittest import mock

from rich.console import Console

from term_timer.config import CubeDevice
from term_timer.exceptions import CubeNotFoundError
from term_timer.interface.design.screen import Screen
from term_timer.scripts.commands.reset import find_address
from term_timer.scripts.commands.reset import reset

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Callable

    from term_timer.bluetooth.annotations import EventDict
    from term_timer.bluetooth.annotations import ResetEventDict

    CubeQueue = asyncio.Queue[list[EventDict] | None]


@dataclass
class FakeDriver:
    """Driver stub carrying only the reset confirmation capability."""

    confirms_reset: bool


class FakeBluetoothInterface:
    """
    BT interface stub for the reset command, no real BLE calls.

    ``on_send`` runs once REQUEST_RESET is sent, standing in for
    whatever the cube pushes onto the queue in response: a reset
    event, a disconnect sentinel, or nothing at all for a timeout.
    """

    scan_timeout = 5

    def __init__(
            self,
            queue: CubeQueue,
            *,
            confirms_reset: bool,
            on_send: Callable[[CubeQueue], None] | None = None,
    ) -> None:
        """Store the queue and the capability the test is exercising."""
        self.queue = queue
        self.driver = FakeDriver(confirms_reset=confirms_reset)
        self.on_send = on_send

    async def scan(  # ruff: ignore[unused-self]
            self, *args: object, **kwargs: object,  # ruff: ignore[unused-method-parameter]
    ) -> None:
        """Report no device found by scanning, unused by these tests."""
        return

    async def __aenter__(
            self, *args: object, **kwargs: object,
    ) -> Self:
        """
        Enter the connection, a no-op for this stub.

        Returns:
            This same instance, as the real interface does.

        """
        return self

    async def send_command(self, command: str) -> bool:  # ruff: ignore[unused-method-parameter]
        """
        Run `on_send` in place of an actual write to the cube.

        Returns:
            True, as the real interface does once the write succeeds.

        """
        if self.on_send:
            self.on_send(self.queue)
        return True

    async def __aexit__(
            self, *args: object,
    ) -> None:
        """Exit the connection, a no-op for this stub."""
        return


def reset_options() -> Namespace:
    """
    Build the options of a reset run against a known address.

    A non-empty address skips the scanning branch entirely.

    Returns:
        The options the command parses its run from.

    """
    return Namespace(
        bluetooth=CubeDevice(address='AA:BB:CC:DD:EE:FF'),
        filter_name='',
    )


def reset_event(result: int) -> list[EventDict]:
    """
    Build a queue payload holding a single reset confirmation.

    Args:
        result: The `result` field the cube's `reset` event carries.

    Returns:
        A one-element event batch, as the queue receives them.

    """
    event: ResetEventDict = {
        'event': 'reset',
        'clock': 0,
        'timestamp': datetime.now(tz=UTC),
        'result': result,
    }
    return [event]


class TestResetCommand(unittest.IsolatedAsyncioTestCase):
    """Tests for the reset command's validation of the cube's answer."""

    async def run_reset(  # ruff: ignore[unused-self]
            self,
            *,
            confirms_reset: bool,
            on_send: Callable[[CubeQueue], None] | None = None,
    ) -> tuple[int, str]:
        """
        Run the reset command against a faked Bluetooth interface.

        Returns:
            The exit code, and what is written of it.

        """
        def factory(queue: CubeQueue) -> FakeBluetoothInterface:
            return FakeBluetoothInterface(
                queue, confirms_reset=confirms_reset, on_send=on_send,
            )

        output = StringIO()
        with (
                mock.patch(
                    'term_timer.scripts.commands.reset.BluetoothInterface',
                    factory,
                ),
                mock.patch(
                    'term_timer.scripts.commands.reset.SOUND_PLAYER',
                ),
                mock.patch(
                    'term_timer.scripts.commands.reset.SCREEN',
                    Screen(Console(file=output)),
                ),
        ):
            code = await reset(reset_options())

        return code, output.getvalue()

    async def test_driver_without_confirmation_succeeds(self) -> None:
        """A driver unable to confirm keeps today's immediate success."""
        code, output = await self.run_reset(confirms_reset=False)

        self.assertEqual(code, 0)
        self.assertIn('reset successfully', output)

    async def test_driver_confirms_successful_reset(self) -> None:
        """A `reset` event with a truthy result reports success."""
        def on_send(queue: CubeQueue) -> None:
            queue.put_nowait(reset_event(1))

        code, output = await self.run_reset(
            confirms_reset=True, on_send=on_send,
        )

        self.assertEqual(code, 0)
        self.assertIn('reset successfully', output)

    async def test_driver_confirms_refused_reset(self) -> None:
        """A `reset` event with a falsy result is reported as a refusal."""
        def on_send(queue: CubeQueue) -> None:
            queue.put_nowait(reset_event(0))

        code, output = await self.run_reset(
            confirms_reset=True, on_send=on_send,
        )

        self.assertEqual(code, 1)
        self.assertIn('refused', output)

    async def test_driver_confirms_but_link_drops(self) -> None:
        """A disconnect sentinel before any `reset` event is a failure."""
        def on_send(queue: CubeQueue) -> None:
            queue.put_nowait(None)

        code, output = await self.run_reset(
            confirms_reset=True, on_send=on_send,
        )

        self.assertEqual(code, 1)
        self.assertIn('did not confirm', output)

    async def test_driver_confirms_but_times_out(self) -> None:
        """No event at all before the timeout is a failure."""
        with mock.patch(
                'term_timer.scripts.commands.reset.'
                'BLUETOOTH_RESET_CONFIRMATION_TIMEOUT',
                0.05,
        ):
            code, output = await self.run_reset(confirms_reset=True)

        self.assertEqual(code, 1)
        self.assertIn('did not confirm', output)

    async def test_other_events_are_not_a_confirmation(self) -> None:
        """What else the cube says is read until its answer comes."""
        battery: list[EventDict] = [{  # type: ignore[typeddict-item]
            'event': 'battery', 'clock': 0, 'level': 50,
        }]

        def on_send(queue: CubeQueue) -> None:
            queue.put_nowait([])
            queue.put_nowait(battery)
            queue.put_nowait(reset_event(1))

        code, output = await self.run_reset(
            confirms_reset=True, on_send=on_send,
        )

        self.assertEqual(code, 0)
        self.assertIn('reset successfully', output)

    async def test_no_time_left(self) -> None:
        """An answer coming once the time is over is not waited for."""
        with mock.patch(
                'term_timer.scripts.commands.reset.'
                'BLUETOOTH_RESET_CONFIRMATION_TIMEOUT', 0,
        ):
            code, output = await self.run_reset(confirms_reset=True)

        self.assertEqual(code, 1)
        self.assertIn('did not confirm', output)

    async def test_address(self) -> None:
        """The cube is scanned only when its address is not known."""
        interface = mock.Mock(scan_timeout=1)
        for known, found, expected in (
                ('AA', None, 'AA'), ('', mock.Mock(address='BB'), 'BB'),
                ('', None, ''),
        ):
            interface.scan = mock.AsyncMock(return_value=found)
            with self.subTest(expected=expected, known=known):
                self.assertEqual(
                    await find_address(
                        interface, CubeDevice(address=known), None,
                    ), expected,
                )
                self.assertEqual(interface.scan.await_count, int(not known))

    async def test_no_cube_around(self) -> None:
        """A cube that is not there is told, and nothing is sent."""
        with mock.patch.object(
                FakeBluetoothInterface, '__aenter__',
                side_effect=CubeNotFoundError,
        ):
            code, output = await self.run_reset(confirms_reset=True)
        self.assertEqual(code, 1)
        self.assertIn('No Bluetooth cube could be found', output)
