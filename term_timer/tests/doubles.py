"""Doubles of a Bluetooth cube, for the tests of what drives one."""
import asyncio
from collections.abc import Callable

WAIT_UNTIL_TIMEOUT = 2.0


async def wait_until(predicate: Callable[[], bool]) -> None:
    """
    Yield to the event loop until ``predicate`` becomes true.

    Deterministic replacement for fixed ``asyncio.sleep`` settles: it
    round-robins the cooperating coroutines without consuming wall-clock
    time and returns as soon as the awaited transition has happened. The
    WAIT_UNTIL_TIMEOUT ceiling guards against a hang, not an expected wait.

    Args:
        predicate: Condition to wait for, polled between loop turns.

    """
    async with asyncio.timeout(WAIT_UNTIL_TIMEOUT):
        while not predicate():  # ruff: ignore[async-busy-wait]
            await asyncio.sleep(0)


class FakeBluetoothClient:
    """Minimal BLE client stub that satisfies truthy checks and .client.name."""

    name: str = 'FakeCube'
    is_connected: bool = True


class FakeBluetoothInterface:
    """Truthy BT interface stub - no real BLE calls."""

    client: FakeBluetoothClient = FakeBluetoothClient()
    driver: None = None

    async def send_command(self, command: str) -> None:
        """Accept any command without side effects."""
