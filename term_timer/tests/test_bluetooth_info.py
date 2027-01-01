"""Tests for the bt-info utility script."""
import asyncio
import json
import logging
import tempfile
import unittest
from argparse import Namespace
from collections.abc import Awaitable
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Any
from typing import cast
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

from cubing_algs.vcube import VCube

from term_timer.bluetooth.annotations import EventDict
from term_timer.bluetooth.constants import BLUETOOTH_EVENTS
from term_timer.config import USE_GYROSCOPE
from term_timer.exceptions import CubeNotFoundError
from term_timer.orientation import get_orientation_moves
from term_timer.scripts.bluetooth_info import ColoredFormatter
from term_timer.scripts.bluetooth_info import SessionReport
from term_timer.scripts.bluetooth_info import client_cb
from term_timer.scripts.bluetooth_info import consumer_cb
from term_timer.scripts.bluetooth_info import linear_regression
from term_timer.scripts.bluetooth_info import main
from term_timer.scripts.bluetooth_info import replay
from term_timer.scripts.bluetooth_info import run
from term_timer.scripts.bluetooth_info import show_state
from term_timer.scripts.bluetooth_info import summarize_events


def facelets_event(facelets: str) -> EventDict:
    """
    Build a facelets event carrying the given cube state.

    Args:
        facelets: The facelet string the cube announces.

    Returns:
        The event as the drivers publish it.

    """
    event: dict[str, Any] = {
        'event': 'facelets',
        'clock': 0,
        'timestamp': datetime.now(),  # ruff: ignore[call-datetime-now-without-tzinfo]
        'serial': 1,
        'facelets': facelets,
        'state': {'CP': [], 'CO': [], 'EP': [], 'EO': []},
    }
    return cast('EventDict', event)


def driver_event(name: str) -> EventDict:
    """
    Build an event of the given name, carrying every payload field.

    The fields of all the event types are merged into one dictionary so
    that a single builder covers the whole contract: a branch reading a
    field its own event type declares always finds it.

    Args:
        name: The value of the 'event' key, handled or not.

    Returns:
        The event as the drivers publish it.

    """
    event: dict[str, Any] = {
        'event': name,
        'clock': 0,
        'timestamp': datetime.now(),  # ruff: ignore[call-datetime-now-without-tzinfo]
        'serial': 1,
        # move, move_history
        'face': 0,
        'direction': 0,
        'move': 'R',
        'local_timestamp': None,
        'cube_timestamp': None,
        # facelets
        'facelets': VCube().state,
        'state': {'CP': [], 'CO': [], 'EP': [], 'EO': []},
        # hardware, gyro-config
        'hardware_name': 'GAN',
        'hardware_version': '1.0',
        'software_version': '1.0',
        'gyroscope_enabled': True,
        'gyroscope_ready': True,
        'restart_no_power': 0,
        # battery
        'level': 80,
        'charging_state': 0,
        # gyro
        'quaternion': {'x': 0.0, 'y': 0.0, 'z': 0.0, 'w': 1.0},
        'velocity': {'x': 0.0, 'y': 0.0, 'z': 0.0},
    }
    return cast('EventDict', event)


async def fake_client(*_args: object, **_kwargs: object) -> None:
    """Stand for a client connecting and leaving without a hitch."""
    await asyncio.sleep(0)


async def missing_cube_client(*_args: object, **_kwargs: object) -> None:
    """
    Stand for a client finding no cube to connect to.

    Raises:
        CubeNotFoundError: Always, that is the point.

    """
    await asyncio.sleep(0)
    raise CubeNotFoundError


async def fake_consumer(*_args: object, **_kwargs: object) -> None:
    """Stand for a consumer having nothing to drain."""
    await asyncio.sleep(0)


class TestLinearRegression(unittest.TestCase):
    """Tests for the least squares regression of bt-info."""

    def test_perfect_line(self) -> None:
        """Test an exact affine relation."""
        slope, intercept = linear_regression(
            [1.0, 2.0, 3.0, 4.0],
            [3.0, 5.0, 7.0, 9.0],
        )

        self.assertAlmostEqual(slope, 2.0)
        self.assertAlmostEqual(intercept, 1.0)

    def test_noisy_line(self) -> None:
        """Test a relation with a residual on each point."""
        slope, intercept = linear_regression(
            [0.0, 1.0, 2.0, 3.0],
            [1.0, 3.0, 4.0, 6.0],
        )

        self.assertAlmostEqual(slope, 1.6)
        self.assertAlmostEqual(intercept, 1.1)

    def test_constant_x(self) -> None:
        """Test a null variance on x, where no slope can be computed."""
        slope, intercept = linear_regression(
            [2.0, 2.0, 2.0],
            [1.0, 5.0, 9.0],
        )

        self.assertAlmostEqual(slope, 1.0)
        self.assertAlmostEqual(intercept, 3.0)

    def test_empty(self) -> None:
        """Test that no data point gives the neutral line."""
        self.assertEqual(
            linear_regression([], []),
            (1.0, 0.0),
        )

    def test_single_point(self) -> None:
        """Test that a single point gives the neutral line through it."""
        self.assertEqual(
            linear_regression([2.0], [5.0]),
            (1.0, 3.0),
        )

    def test_mismatched_lengths(self) -> None:
        """Test that two series of different sizes are refused."""
        with self.assertRaises(ValueError):
            linear_regression([1.0, 2.0, 3.0], [1.0, 2.0])

        with self.assertRaises(ValueError):
            linear_regression([1.0, 2.0], [1.0, 2.0, 3.0])


class TestShowStateTiming(unittest.TestCase):
    """Tests for the rendering duration reported by show_state."""

    def setUp(self) -> None:
        """Build the orientation and the solved cube used by the renders."""
        self.orientation_moves = get_orientation_moves('UF')
        self.cube = VCube()

    def test_render_is_timed(self) -> None:
        """Test that a rendering reports its duration in the log."""
        with (
                patch(
                    'term_timer.scripts.bluetooth_info.'
                    'SHOW_STATE_SLOW_THRESHOLD',
                    float('inf'),
                ),
                self.assertLogs(
                    'term_timer.scripts.bluetooth_info',
                    level=logging.DEBUG,
                ) as logs,
        ):
            show_state(
                ['R@100', 'U@200'],
                self.orientation_moves,
                self.cube,
            )

        records = [
            record for record in logs.records
            if record.getMessage().startswith('SHOW STATE:')
        ]

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].levelno, logging.DEBUG)
        self.assertEqual(records[0].args[0], 2)  # type: ignore[index]

    def test_empty_render_is_timed(self) -> None:
        """Test that a rendering without any move is timed too."""
        with self.assertLogs(
                'term_timer.scripts.bluetooth_info',
                level=logging.DEBUG,
        ) as logs:
            show_state([], self.orientation_moves, self.cube)

        records = [
            record for record in logs.records
            if record.getMessage().startswith('SHOW STATE:')
        ]

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].args[0], 0)  # type: ignore[index]

    def test_slow_render_is_warned(self) -> None:
        """Test that a rendering above the threshold is raised to warning."""
        with (
                patch(
                    'term_timer.scripts.bluetooth_info.'
                    'SHOW_STATE_SLOW_THRESHOLD',
                    -1.0,
                ),
                self.assertLogs(
                    'term_timer.scripts.bluetooth_info',
                    level=logging.DEBUG,
                ) as logs,
        ):
            show_state(
                ['R@100'],
                self.orientation_moves,
                self.cube,
            )

        records = [
            record for record in logs.records
            if record.getMessage().startswith('SHOW STATE:')
        ]

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].levelno, logging.WARNING)


class TestSessionReport(unittest.TestCase):
    """Tests for the closing summary of a session."""

    def summary(self, report: SessionReport) -> str:
        """
        Capture the summary block a report logs.

        Args:
            report: The report to summarize.

        Returns:
            The logged message, colors included.

        """
        with self.assertLogs(
                'term_timer.scripts.bluetooth_info',
                level=logging.INFO,
        ) as logs:
            report.log_summary()

        return logs.records[0].getMessage()

    def test_events_are_counted_by_type(self) -> None:
        """Test that the summary counts the events of each type."""
        report = SessionReport(
            events=[
                facelets_event(VCube().state),
                facelets_event(VCube().state),
            ],
        )

        summary = self.summary(report)

        self.assertIn('Duration', summary)
        self.assertIn('2', summary)
        self.assertIn('facelets', summary)

    def test_empty_session_is_summarized(self) -> None:
        """Test that a session without any event still says so."""
        self.assertIn('none', self.summary(SessionReport()))

    def test_desynchros_are_reported(self) -> None:
        """Test that the checked facelets are reported when there are."""
        report = SessionReport(facelets_checked=47, desynchronisations=3)

        summary = self.summary(report)

        self.assertIn('Desynchros', summary)
        self.assertIn('47 facelets checked', summary)

    def test_desynchros_are_skipped_without_check(self) -> None:
        """Test that no line is written when nothing was ever checked."""
        self.assertNotIn('Desynchros', self.summary(SessionReport()))


class TestConsumerDesynchronisation(unittest.IsolatedAsyncioTestCase):
    """Tests for the desynchronisations counted by the consumer."""

    @staticmethod
    async def consume(states: list[str]) -> SessionReport:
        """
        Run the consumer over facelets events, then disconnect.

        Args:
            states: The successive cube states the cube announces.

        Returns:
            The report the consumer filled.

        """
        queue: asyncio.Queue[list[EventDict] | None] = asyncio.Queue()
        for state in states:
            queue.put_nowait([facelets_event(state)])
        queue.put_nowait(None)

        report = SessionReport()

        with patch('term_timer.scripts.bluetooth_info.SOUND_PLAYER'):
            await consumer_cb(
                queue,
                report,
                show_cube=False,
                use_gyroscope=True,
                orientation_faces='UF',
            )

        return report

    async def test_desynchronisation_is_counted(self) -> None:
        """Test that facelets contradicting the moves are counted."""
        turned = VCube()
        turned.rotate('R')

        report = await self.consume(
            [VCube().state, turned.state],
        )

        self.assertEqual(report.facelets_checked, 1)
        self.assertEqual(report.desynchronisations, 1)

    async def test_synchronized_facelets_are_not_counted(self) -> None:
        """Test that facelets agreeing with the moves count as checked."""
        report = await self.consume(
            [VCube().state, VCube().state, VCube().state],
        )

        self.assertEqual(report.facelets_checked, 2)
        self.assertEqual(report.desynchronisations, 0)


class TestConsumerEventCoverage(unittest.IsolatedAsyncioTestCase):
    """Tests that the consumer covers what the drivers publish."""

    @staticmethod
    async def consume(event: EventDict) -> list[str]:
        """
        Run the consumer over a single event, then disconnect.

        Args:
            event: The event the cube announces.

        Returns:
            The names of the events that fell into the unhandled branch.

        """
        queue: asyncio.Queue[list[EventDict] | None] = asyncio.Queue()
        queue.put_nowait([event])
        queue.put_nowait(None)

        with (
                patch('term_timer.scripts.bluetooth_info.SOUND_PLAYER'),
                patch('term_timer.scripts.bluetooth_info.logger') as logged,
        ):
            await consumer_cb(
                queue,
                SessionReport(),
                show_cube=False,
                use_gyroscope=True,
                orientation_faces='UF',
            )

        return [
            call.args[1]
            for call in logged.warning.call_args_list
            if 'UNHANDLED' in str(call.args[0])
        ]

    async def test_every_driver_event_is_handled(self) -> None:
        """Test that no event of the contract reaches the repli branch."""
        # bt-info never sends REQUEST_RESET, so a cube never confirms a
        # reset to it and the event stays out of the consumer
        for name in sorted(BLUETOOTH_EVENTS - {'reset'}):
            with self.subTest(event=name):
                self.assertEqual(await self.consume(driver_event(name)), [])

    async def test_unknown_event_is_reported(self) -> None:
        """Test that an event outside the contract is caught, as a proof."""
        self.assertEqual(
            await self.consume(driver_event('nonsense')),
            ['nonsense'],
        )


class TestConsumerPartialHardware(unittest.IsolatedAsyncioTestCase):
    """Tests for the hardware info the Gen4 cubes send in parts."""

    @staticmethod
    async def consume(events: list[EventDict]) -> list[str]:
        """
        Run the consumer over the events, then disconnect.

        Args:
            events: The events the cube announces, one by notification.

        Returns:
            The successive titles the consumer set on the terminal.

        """
        queue: asyncio.Queue[list[EventDict] | None] = asyncio.Queue()
        for event in events:
            queue.put_nowait([event])
        queue.put_nowait(None)

        with (
                patch('term_timer.scripts.bluetooth_info.SOUND_PLAYER'),
                patch(
                    'term_timer.scripts.bluetooth_info.SCREEN',
                ) as screen,
        ):
            await consumer_cb(
                queue,
                SessionReport(),
                show_cube=False,
                use_gyroscope=True,
                orientation_faces='UF',
            )

        return [call.args[0] for call in screen.title.call_args_list]

    @staticmethod
    def hardware_event(**fields: str | bool) -> EventDict:
        """
        Build a hardware event carrying only the given fields.

        Args:
            fields: The hardware fields this notification carries.

        Returns:
            The event as a Gen4 driver publishes it.

        """
        event: dict[str, Any] = {
            'event': 'hardware',
            'clock': 0,
            'timestamp': datetime.now(),  # ruff: ignore[call-datetime-now-without-tzinfo]
            **fields,
        }
        return cast('EventDict', event)

    async def test_partial_hardware_events_are_accumulated(self) -> None:
        """Test that the fields sent one by one build the whole title."""
        titles = await self.consume(
            [
                self.hardware_event(hardware_version='1.0'),
                self.hardware_event(software_version='2.3'),
                self.hardware_event(hardware_name='GANi4'),
            ],
        )

        self.assertEqual(
            titles,
            [
                '1.0 - ',
                '1.0 2.3 - ',
                'GANi4 1.0 2.3 - ',
            ],
        )

    async def test_product_date_alone_is_handled(self) -> None:
        """Test that a hardware event of its own carries no name."""
        self.assertEqual(
            await self.consume(
                [self.hardware_event(product_date='2026-01-31')],
            ),
            [' - '],
        )

    async def test_controls_are_not_logged(self) -> None:
        """A name writes no terminal code nor line of its own in the log."""
        with self.assertLogs(MODULE, logging.INFO) as logs:
            await self.consume(
                [
                    self.hardware_event(
                        hardware_name=(
                            'GAN\x1b]52;c;SGk=\x1b\\\x07\x9b2J\r\n[b]é'
                        ),
                        gyroscope_enabled=True,
                    ),
                ],
            )

        self.assertIn(
            'CONSUMER: Hardware '
            'hardware_name: GAN]52;c;SGk=\\2J[b]é, gyroscope_enabled: True',
            [record.getMessage() for record in logs.records],
        )


class TestConsumerGyroscope(unittest.IsolatedAsyncioTestCase):
    """Tests for the gyroscope toggle of the consumer."""

    async def consume(self, *, use_gyroscope: bool) -> list[str]:
        """
        Drain two gyro events a half turn apart from each other.

        Args:
            use_gyroscope: The setting handed to the consumer.

        Returns:
            The messages logged at the INFO level.

        """
        still = driver_event('gyro')
        turned = driver_event('gyro')
        turned['quaternion'] = {  # type: ignore[typeddict-unknown-key]
            'x': 1.0, 'y': 0.0, 'z': 0.0, 'w': 0.0,
        }

        queue: asyncio.Queue[list[EventDict] | None] = asyncio.Queue()
        queue.put_nowait([still, turned])
        queue.put_nowait(None)

        with (
                patch('term_timer.scripts.bluetooth_info.SOUND_PLAYER'),
                self.assertLogs(
                    'term_timer.scripts.bluetooth_info',
                    level=logging.INFO,
                ) as logs,
        ):
            await consumer_cb(
                queue,
                SessionReport(),
                show_cube=False,
                use_gyroscope=use_gyroscope,
                orientation_faces='UF',
            )

        return [record.getMessage() for record in logs.records]

    async def test_rotations_are_detected(self) -> None:
        """Test that a used gyroscope reports the rotations it sees."""
        messages = await self.consume(use_gyroscope=True)

        self.assertTrue(
            any('Rotation:' in message for message in messages),
        )
        # The hold is told from the first sample, then when it changes
        holds = [
            message.split('Hold: ')[1] for message in messages
            if 'Hold: ' in message
        ]
        self.assertEqual(len(holds), 2)
        self.assertNotIn('usual', holds[0])
        self.assertIn('(usual one: UF)', holds[1])

    async def test_rotations_are_ignored(self) -> None:
        """Test that an unused gyroscope reports nothing at all."""
        messages = await self.consume(use_gyroscope=False)

        self.assertFalse(
            any('Rotation:' in message for message in messages),
        )
        self.assertFalse(
            any('threshold for rotation' in message for message in messages),
        )


class TestRunExitCode(unittest.IsolatedAsyncioTestCase):
    """Tests for the exit code a session ends on."""

    def setUp(self) -> None:
        """Build the options of a plain live session."""
        self.options = Namespace(
            input='',
            output='',
            time=1,
            filter_name='',
            use_gyroscope=None,
            send_gyro_enable=False,
            send_gyro_disable=False,
            show_cube=False,
            orientation='UF',
            rotation_threshold=75.0,
        )

    async def run_session(
            self,
            client: Callable[..., Awaitable[None]],
    ) -> tuple[int, list[str]]:
        """
        Run a session over a faked client and consumer.

        Args:
            client: The coroutine function standing for the client.

        Returns:
            The exit code and the messages logged by the session.

        """
        with (
                patch(
                    'term_timer.scripts.bluetooth_info.client_cb',
                    client,
                ),
                patch(
                    'term_timer.scripts.bluetooth_info.consumer_cb',
                    fake_consumer,
                ),
                self.assertLogs(
                    'term_timer.scripts.bluetooth_info',
                    level=logging.INFO,
                ) as logs,
        ):
            code = await run(self.options)

        return code, [record.getMessage() for record in logs.records]

    async def test_missing_cube_fails(self) -> None:
        """Test that a session without any cube reports a failure."""
        code, messages = await self.run_session(missing_cube_client)

        self.assertEqual(code, 1)
        self.assertTrue(
            any('No Bluetooth cube found' in message for message in messages),
        )
        self.assertNotIn('Bye bye', messages)

    async def test_session_succeeds(self) -> None:
        """Test that a session that took place succeeds and summarizes."""
        code, messages = await self.run_session(fake_client)

        self.assertEqual(code, 0)
        self.assertIn('Bye bye', messages)
        self.assertTrue(
            any(message.startswith('Session summary:')
                for message in messages),
        )

    async def test_replay_succeeds(self) -> None:
        """Test that a replay never reports a connection failure."""
        self.options.input = 'events.json'

        with patch('term_timer.scripts.bluetooth_info.replay') as replayer:
            code = await run(self.options)

        self.assertEqual(code, 0)
        replayer.assert_called_once_with(
            self.options, use_gyroscope=USE_GYROSCOPE,
        )


MODULE = 'term_timer.scripts.bluetooth_info'

HALF_TURN = {'x': 1.0, 'y': 0.0, 'z': 0.0, 'w': 0.0}


def timed_event(name: str, seconds: float, **fields: object) -> EventDict:
    """
    Build an event of a given date.

    Returns:
        The event, the cube being twice as slow as this machine.

    """
    start = datetime(2026, 1, 1)  # ruff: ignore[call-datetime-without-tzinfo]
    event = {
        **{
            key: value for key, value in driver_event(name).items()
            if key != 'cube_timestamp'
        },
        'clock': int(seconds * 10 ** 9),
        'timestamp': start,
        **fields,
    }
    if name == 'move':
        event['local_timestamp'] = start + timedelta(seconds=2 * seconds)
        event.setdefault('cube_timestamp', 1000 * seconds)
    else:
        del event['local_timestamp']
    return cast('EventDict', event)


class TestLogs(unittest.TestCase):
    """Tests for what is written of a session."""

    def test_level_in_color(self) -> None:
        """The level is in color, the record being left as it is."""
        record = logging.makeLogRecord({'levelname': 'INFO', 'msg': 'Hop'})
        text = ColoredFormatter('%(levelname)s %(message)s').format(record)

        self.assertEqual(text, '\033[32mINFO   \033[0m Hop')
        self.assertEqual(record.levelname, 'INFO')

    def test_nothing_to_show(self) -> None:
        """Without a move nor a cube, there is nothing to say."""
        with self.assertNoLogs(MODULE, logging.INFO):
            show_state([], get_orientation_moves('UF'), None)


class TestConsumerShowsTheCube(unittest.IsolatedAsyncioTestCase):
    """Tests for the cube drawn as it is turned."""

    async def test_unsolved(self) -> None:
        """A cube met unsolved is told, and drawn."""
        queue: asyncio.Queue[list[EventDict] | None] = asyncio.Queue()
        cube = VCube()
        cube.rotate('R')
        still = driver_event('gyro')
        queue.put_nowait([facelets_event(cube.state), still, still])
        queue.put_nowait(None)

        with (
                patch(f'{ MODULE }.SOUND_PLAYER'),
                patch(f'{ MODULE }.show_state') as shown,
                self.assertLogs(MODULE, logging.WARNING) as logs,
        ):
            await consumer_cb(
                queue, SessionReport(), show_cube=True, use_gyroscope=True,
                orientation_faces='UF',
            )

        self.assertIn('not in solved state', logs.output[0])
        # Once for the cube, a cube held still having nothing to add
        shown.assert_called_once()


class TestClient(unittest.IsolatedAsyncioTestCase):
    """Tests for the connection to the cube."""

    async def connect(
            self, *, enable: bool = False, disable: bool = False,
            error: Exception | None = None,
    ) -> list[str]:
        """
        Stay connected for no time at all.

        Returns:
            The commands sent to the cube.

        """
        interface = MagicMock(
            send_init_commands=AsyncMock(), send_command=AsyncMock(),
        )
        interface.__aenter__ = AsyncMock(side_effect=error)
        interface.__aexit__ = AsyncMock()
        self.queue: asyncio.Queue[list[EventDict] | None] = asyncio.Queue()

        with (
                patch(f'{ MODULE }.BluetoothInterface', return_value=interface),
                patch(f'{ MODULE }.SOUND_PLAYER'),
        ):
            await client_cb(
                self.queue, 0, 'GAN', use_gyroscope=True,
                send_gyro_enable=enable, send_gyro_disable=disable,
            )
        interface.__aenter__.assert_awaited_once_with(
            filter_name='GAN', use_gyroscope=True,
        )
        interface.__aexit__.assert_awaited_once()

        return [call.args[0] for call in interface.send_command.call_args_list]

    async def test_commands(self) -> None:
        """The gyroscope is only touched when it is asked for."""
        self.assertEqual(await self.connect(), [])
        self.assertEqual(
            await self.connect(enable=True), ['REQUEST_ENABLE_GYRO'],
        )
        self.assertEqual(
            await self.connect(disable=True), ['REQUEST_DISABLE_GYRO'],
        )
        self.assertIsNone(self.queue.get_nowait())

    async def test_no_cube(self) -> None:
        """Without a cube, the consumer is told not to wait."""
        with self.assertRaises(CubeNotFoundError):
            await self.connect(error=CubeNotFoundError())

        self.assertIsNone(self.queue.get_nowait())


class TestFiles(unittest.TestCase):
    """Tests for the events written to a file, and read back."""

    def setUp(self) -> None:
        """Take a file."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'events.json'

    def test_summary(self) -> None:
        """The clocks are compared, and what can be replayed is written."""
        events = [
            timed_event(name, second)
            for second in range(3) for name in ('move', 'gyro')
        ]
        events += [
            timed_event('move', 4, cube_timestamp=None),
            timed_event('facelets', 5),
            timed_event('battery', 6),
        ]
        with self.assertLogs(MODULE, logging.INFO) as logs:
            summarize_events(events, str(self.path))

        text = '\n'.join(logs.output)
        self.assertIn('Slope: 2.000000', text)
        self.assertIn('Gyro frequency: 1.5000Hz', text)
        written = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(
            [event['event'] for event in written],
            ['move', 'gyro'] * 3 + ['facelets'],
        )

    def test_nothing_to_summarize(self) -> None:
        """Two events are not enough to compare anything."""
        with self.assertNoLogs(MODULE, logging.INFO):
            summarize_events([timed_event('move', 1)], '')

    def replay(self, *, use_gyroscope: bool, show_cube: bool) -> list[str]:
        """
        Write a session, then play it again.

        Returns:
            The moves shown at the end.

        """
        self.path.write_text(json.dumps([
            {'event': 'facelets', 'clock': 0, 'facelets': VCube().state},
            {'event': 'gyro', 'clock': 0,
             'quaternion': {'x': 0.0, 'y': 0.0, 'z': 0.0, 'w': 1.0}},
            {'event': 'gyro', 'clock': 10 ** 9, 'quaternion': HALF_TURN},
            {'event': 'move', 'clock': 2 * 10 ** 9, 'face': 1,
             'direction': 0, 'move': 'R'},
            {'event': 'battery', 'clock': 3 * 10 ** 9, 'level': 80},
        ]), encoding='utf-8')

        with patch(f'{ MODULE }.show_state') as shown:
            replay(
                Namespace(
                    input=str(self.path), orientation='UF',
                    rotation_threshold=60.0, show_cube=show_cube,
                ),
                use_gyroscope=use_gyroscope,
            )
        cube = shown.call_args.args[2]
        self.assertEqual(cube is not None, show_cube)

        return list(shown.call_args.args[0])

    def test_replay(self) -> None:
        """The moves come back, with the rotations if they are wanted."""
        self.assertEqual(
            self.replay(use_gyroscope=False, show_cube=True), ['R@2000'],
        )
        moves = self.replay(use_gyroscope=True, show_cube=False)
        self.assertEqual(moves[-1], 'R@2000')
        self.assertEqual({move[0] for move in moves[:-1]}, {'x'})


class TestMain(unittest.TestCase):
    """Tests for the command line."""

    def launch(self, *arguments: str) -> Namespace:
        """
        Launch the command, no log file being opened.

        Returns:
            The options the session is run with.

        """
        session = AsyncMock(return_value=3)
        with (
                patch('sys.argv', ['bt-info', *arguments]),
                patch(f'{ MODULE }.logging.config.dictConfig'),
                patch(f'{ MODULE }.run', session),
        ):
            self.assertEqual(main(), 3)

        return cast('Namespace', session.call_args.args[0])

    def test_defaults(self) -> None:
        """Ten seconds, and nothing sent to the cube."""
        options = self.launch()

        self.assertEqual(options.time, 10)
        self.assertFalse(options.send_gyro_enable or options.send_gyro_disable)
        self.assertIsNone(options.use_gyroscope)

    def test_verbose(self) -> None:
        """The console says everything, the log file being left alone."""
        console = logging.StreamHandler()
        console.setLevel(logging.INFO)
        logger = logging.getLogger('term_timer')
        with patch.object(logger, 'handlers', [console]):
            self.assertEqual(self.launch('-v', '-t', '3').time, 3)

        self.assertEqual(console.level, logging.DEBUG)
