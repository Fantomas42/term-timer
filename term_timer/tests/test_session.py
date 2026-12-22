"""Tests for the shared plumbing of the solving commands."""
import unittest
from argparse import Namespace
from typing import TYPE_CHECKING
from typing import Any
from typing import cast
from unittest import mock

from cubing_algs.exceptions import InvalidMoveError

from term_timer.config import CubeDevice
from term_timer.exceptions import CubeDisconnectedError
from term_timer.scripts.commands.session import solve_session

if TYPE_CHECKING:
    from term_timer.interface import SolveInterface


class SessionInterfaceDouble:
    """A solving interface counting the Bluetooth calls it receives."""

    def __init__(
            self,
            bluetooth_replay: dict[str, Any] | None = None,
            failure: Exception | None = None,
    ) -> None:
        """
        Build a double, optionally failing the attempts it runs.

        Args:
            bluetooth_replay: The replay payload the session drives.
            failure: The error every attempt raises, None to succeed.

        """
        self.bluetooth_replay = bluetooth_replay
        self.failure = failure
        self.bluetooth_interface: object | None = None
        self.connections = 0
        self.disconnections = 0
        self.gyroscope: bool | None = None
        self.cube: CubeDevice | None = None

    async def start(self) -> bool:
        """
        Run one attempt of the session.

        Returns:
            Whether the attempt was completed.

        """
        if self.failure is not None:
            raise self.failure

        return True

    async def bluetooth_connect(
            self,
            device: CubeDevice | None = None,
            *,
            use_gyroscope: bool | None = None,
    ) -> None:
        """Open a connection, as the real interface would."""
        self.connections += 1
        self.gyroscope = use_gyroscope
        self.cube = device
        self.bluetooth_interface = object()

    async def bluetooth_disconnect(self) -> None:
        """Close the connection the session opened."""
        self.disconnections += 1


def session_options(*, bluetooth: bool = False) -> Namespace:
    """
    Build the options a solving command hands to the session.

    Args:
        bluetooth: Whether the command asks for a cube.

    Returns:
        The parsed namespace stand-in.

    """
    return Namespace(
        bluetooth=CubeDevice(label='gan12') if bluetooth else None,
        use_gyroscope=False,
    )


class TestSolveSession(unittest.IsolatedAsyncioTestCase):
    """Tests for the connection and exit code held around a session."""

    async def test_normal_exit_disconnects_on_zero(self) -> None:
        """A session run to its end reports a success and hangs up."""
        double = SessionInterfaceDouble()

        async with solve_session(
                cast('SolveInterface', double),
                session_options(bluetooth=True),
        ) as outcome:
            await double.start()

        self.assertEqual(outcome.code, 0)
        self.assertEqual(double.connections, 1)
        self.assertEqual(double.disconnections, 1)

    async def test_invalid_move_ends_the_session_on_one(self) -> None:
        """A move the cube cannot make stops the session, printed."""
        double = SessionInterfaceDouble(
            failure=InvalidMoveError('Invalid move: Z'),
        )

        with mock.patch(
                'term_timer.scripts.commands.session.console',
        ) as printer:
            async with solve_session(
                    cast('SolveInterface', double),
                    session_options(bluetooth=True),
            ) as outcome:
                await double.start()

        self.assertEqual(outcome.code, 1)
        self.assertEqual(double.disconnections, 1)
        self.assertIn('Invalid move: Z', printer.print.call_args.args)

    async def test_lost_cube_ends_the_session_on_one(self) -> None:
        """A cube announcing its disconnection ends the session."""
        double = SessionInterfaceDouble(
            failure=CubeDisconnectedError('Cube disconnected'),
        )

        with mock.patch(
                'term_timer.scripts.commands.session.console',
        ) as printer:
            async with solve_session(
                    cast('SolveInterface', double),
                    session_options(bluetooth=True),
            ) as outcome:
                await double.start()

        self.assertEqual(outcome.code, 1)
        self.assertEqual(double.disconnections, 1)
        self.assertIn('Cube disconnected', printer.print.call_args.args)

    async def test_other_exception_still_disconnects(self) -> None:
        """The cube is released whatever ends the session."""
        double = SessionInterfaceDouble(failure=ValueError('boom'))

        with self.assertRaises(ValueError):
            async with solve_session(
                    cast('SolveInterface', double),
                    session_options(bluetooth=True),
            ):
                await double.start()

        self.assertEqual(double.disconnections, 1)

    async def test_no_cube_asked_connects_nothing(self) -> None:
        """A session run on the keyboard never touches Bluetooth."""
        double = SessionInterfaceDouble()

        async with solve_session(
                cast('SolveInterface', double),
                session_options(),
        ) as outcome:
            await double.start()

        self.assertEqual(outcome.code, 0)
        self.assertEqual(double.connections, 0)
        self.assertEqual(double.disconnections, 0)

    async def test_replay_connects_without_the_flag(self) -> None:
        """A replayed solve file drives the cube interface on its own."""
        double = SessionInterfaceDouble({'solves': []})

        async with solve_session(
                cast('SolveInterface', double),
                session_options(),
        ):
            await double.start()

        self.assertEqual(double.connections, 1)
        self.assertEqual(double.disconnections, 1)

    async def test_session_holds_a_wake_lock(self) -> None:
        """Solving on a cube keeps the screen awake, released at the end."""
        double = SessionInterfaceDouble()

        with mock.patch(
                'term_timer.scripts.commands.session.keep_awake',
        ) as wake_lock:
            async with solve_session(
                    cast('SolveInterface', double),
                    session_options(bluetooth=True),
            ):
                await double.start()

        wake_lock.assert_called_once_with()
        self.assertEqual(wake_lock.return_value.__exit__.call_count, 1)

    async def test_gyroscope_option_is_carried(self) -> None:
        """The connection is opened with the orientation the user asked."""
        double = SessionInterfaceDouble()
        options = session_options(bluetooth=True)
        options.use_gyroscope = True

        async with solve_session(cast('SolveInterface', double), options):
            await double.start()

        self.assertTrue(double.gyroscope)
