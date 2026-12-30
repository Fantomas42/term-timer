"""Tests for the parts of the terminal client, without a process."""
import asyncio
import importlib.util
import json
import math
import os
import pty
import signal
import termios
import time
import unittest
from argparse import Namespace
from io import StringIO
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import ClassVar
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import Mock
from unittest.mock import patch

from cubing_algs.move import Move
from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube
from rich.console import Console

from term_timer.arguments import get_arguments
from term_timer.bluetooth.gyroscope import HOLDS
from term_timer.bluetooth.gyroscope import HoldTracker
from term_timer.bluetooth.gyroscope import Quaternion
from term_timer.client import keyboard as keyboard_module
from term_timer.client.connection import DaemonGoneError
from term_timer.client.cube import CubeSource
from term_timer.client.keyboard import Key
from term_timer.client.keyboard import Keyboard
from term_timer.client.launcher import LaunchError
from term_timer.client.request import session_request
from term_timer.client.screen import SolveScreen
from term_timer.client.solve import CLOCK_REACH
from term_timer.client.solve import RETURNS
from term_timer.client.solve import SolveClient
from term_timer.config import USE_GYROSCOPE
from term_timer.constants import SECOND
from term_timer.engine.cube import FollowedCube
from term_timer.engine.progress import ScrambleProgress
from term_timer.interface.design.bricks.text import HARD_SPACE
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import current_theme
from term_timer.interface.screens.result import Figures
from term_timer.interface.screens.running import draw_running
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import ProtocolError
from term_timer.tests.test_interface_design_session import Window
from term_timer.tests.test_interface_scrambler import pinned

if TYPE_CHECKING:
    from term_timer.bluetooth.annotations import EventDict

SOLVED = 'UUUUUUUUURRRRRRRRRFFFFFFFFFDDDDDDDDDLLLLLLLLLBBBBBBBBB'


def parse(*arguments: str) -> Namespace:
    """
    Parse a command line of ``solve``.

    Returns:
        Its options.

    """
    with patch('sys.argv', ['term-timer', 'solve', *arguments]):
        return get_arguments()


def build_client(
        *arguments: str, scrambles: list[str] | None = None,
) -> SolveClient:
    """
    Build a client whose daemon says yes to everything.

    Returns:
        The client.

    """
    options = parse(*arguments)
    client = SolveClient(
        options, session_request(options, options.session, scrambles or []),
    )
    client.sid = 's1'
    client.daemon.request = AsyncMock(  # type: ignore[method-assign]
        return_value={},
    )

    return client


def commands(client: SolveClient) -> list[tuple[str, dict[str, Any]]]:
    """
    Tell what was asked to the daemon.

    Returns:
        The commands and their arguments, without the session.

    """
    mock = client.daemon.request
    assert isinstance(mock, AsyncMock)  # ruff: ignore[assert]

    return [
        (
            call.args[0],
            {
                name: value for name, value in call.kwargs.items()
                if name != 'sid'
            },
        )
        for call in mock.call_args_list
    ]


class TestKeyboard(unittest.IsolatedAsyncioTestCase):
    """The keys, one by one and dated."""

    def setUp(self) -> None:
        """Type on a terminal of its own."""
        self.master, slave = pty.openpty()
        self.addCleanup(os.close, self.master)
        self.addCleanup(os.close, slave)
        self.slave = slave
        self.keys: list[Key] = []
        stdin = patch('sys.stdin')
        stdin.start().fileno.return_value = slave
        self.addCleanup(stdin.stop)

    def echoes(self) -> bool:
        """
        Tell whether the terminal shows what is typed.

        Returns:
            True when it does.

        """
        return bool(termios.tcgetattr(self.slave)[3] & termios.ECHO)

    def test_keys_and_arrows(self) -> None:
        """An arrow is one key, not an escape followed by letters."""
        keyboard = Keyboard(self.keys.append, self.fail)
        keyboard.press('dz', 1)
        keyboard.press('\x1b[A', 2)
        keyboard.press('\x1b', 3)
        self.assertEqual(
            self.keys, [('d', 1), ('z', 1), ('\x1b[A', 2), ('\x1b', 3)],
        )

    async def test_terminal_left_silent(self) -> None:
        """A terminal left as a killed client had it is repaired."""
        settings = termios.tcgetattr(self.slave)
        settings[3] &= ~(termios.ICANON | termios.ECHO)
        termios.tcsetattr(self.slave, termios.TCSANOW, settings)

        with Keyboard(self.keys.append, self.fail):
            self.assertFalse(self.echoes())
            # The panic keys stay signals, no byte is read of them
            self.assertTrue(termios.tcgetattr(self.slave)[3] & termios.ISIG)
        self.assertTrue(self.echoes())

    async def test_signals_lose_nothing(self) -> None:
        """A signal of the keyboard drops nothing of what is written."""
        def drops() -> bool:
            return not termios.tcgetattr(self.slave)[3] & termios.NOFLSH

        self.assertTrue(drops())
        with Keyboard(self.keys.append, self.fail):
            self.assertFalse(drops())
        self.assertTrue(drops())

    def test_place_of_the_cursor(self) -> None:
        """What the terminal answers is not typed, F3 still is."""
        keyboard = Keyboard(self.keys.append, self.fail)
        with patch('term_timer.client.keyboard.SCREEN.region') as region:
            keyboard.press('d\x1b[12;1Rz', 1)
            keyboard.press('\x1b[7;1R', 2)
            keyboard.press('\x1b[1;2R', 3)
        self.assertEqual(self.keys, [('d', 1), ('z', 1), ('\x1b[1;2R', 3)])
        self.assertEqual(
            [call.args for call in region.locate.call_args_list],
            [(12,), (7,)],
        )

    async def test_place_without_a_region(self) -> None:
        """An answer nobody waits for is no key either."""
        keyboard = Keyboard(self.keys.append, self.fail)
        keyboard.press('\x1b[12;1R', 1)
        self.assertEqual(self.keys, [])

    async def test_suspended(self) -> None:
        """Stopped, the shell finds a terminal that shows what is typed."""
        seen: list[bool] = []
        with patch(
                'term_timer.client.keyboard.signal.raise_signal',
                side_effect=lambda _: seen.append(self.echoes()),
        ), Keyboard(self.keys.append, self.fail) as keyboard:
            keyboard.suspend()
            seen.append(self.echoes())
        self.assertEqual(seen, [True, False])
        self.assertTrue(self.echoes())

    async def test_no_way_to_resume(self) -> None:
        """Whoever ignores Ctrl+Z goes on ignoring it."""
        former = signal.signal(signal.SIGTSTP, signal.SIG_IGN)
        self.addCleanup(signal.signal, signal.SIGTSTP, former)
        with Keyboard(self.keys.append, self.fail) as keyboard:
            self.assertFalse(keyboard.suspends)
        self.assertEqual(signal.getsignal(signal.SIGTSTP), signal.SIG_IGN)

    async def test_terminal_gone(self) -> None:
        """A terminal closed is given back to nobody, without an error."""
        keyboard = Keyboard(self.keys.append, self.fail)
        keyboard.settings = termios.tcgetattr(self.slave)
        keyboard.descriptor = os.open(os.devnull, os.O_RDONLY)
        self.addCleanup(os.close, keyboard.descriptor)
        with self.assertLogs('term_timer.client.keyboard', 'INFO') as logs:
            keyboard.give_back()
        self.assertIn('The terminal is gone', logs.output[0])

    async def test_terminal_unreadable(self) -> None:
        """A terminal that cannot be read is a terminal closed."""
        closed = Mock()
        with Keyboard(self.keys.append, closed) as keyboard, patch(
                'term_timer.client.keyboard.os.read', side_effect=OSError,
        ):
            keyboard.read()
        closed.assert_called_once_with()
        self.assertEqual(self.keys, [])

    async def test_windows(self) -> None:
        """Without anything to be told by, the keyboard is looked at."""
        typed = [b'a', b'b']
        console = MagicMock(
            kbhit=lambda: bool(typed), getch=lambda: typed.pop(0),
        )
        spec = importlib.util.spec_from_file_location(
            'windows_keyboard', keyboard_module.__file__,
        )
        assert spec is not None  # ruff: ignore[assert]
        assert spec.loader is not None  # ruff: ignore[assert]
        windows = importlib.util.module_from_spec(spec)
        with patch.dict('sys.modules', msvcrt=console), \
                patch('sys.platform', 'win32'):
            spec.loader.exec_module(windows)

        heard = asyncio.Event()

        def pressed(key: Key) -> None:
            self.keys.append(key)
            if key.char == 'c':
                heard.set()

        with windows.Keyboard(pressed, self.fail) as keyboard:
            self.assertEqual([key.char for key in self.keys], ['a', 'b'])
            typed.append(b'c')
            async with asyncio.timeout(5):
                await heard.wait()
        self.assertTrue(keyboard.poll.cancelled())
        self.assertTrue(self.echoes())

        # Never looked at, there is nothing to stop
        windows.Keyboard(self.keys.append, self.fail).__exit__(
            None, None, None,
        )


class TestCubeSource(unittest.IsolatedAsyncioTestCase):
    """What the cube says goes to the daemon."""

    def setUp(self) -> None:
        """Hold a cube, solved."""
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.cube = CubeSource()
        self.cube.lost = self.fail
        self.cube.tracker = HoldTracker('UF')

    async def send(self, topic: str, **data: Any) -> None:  # ruff: ignore[any-type]
        """Note what is sent."""
        self.sent.append((topic, data))

    async def take(self, **event: Any) -> None:  # ruff: ignore[any-type]
        """Give an event to the cube."""
        taken: EventDict = event  # type: ignore[assignment]
        await self.cube.take(taken)

    async def test_moves(self) -> None:
        """A move is followed even when nobody hears it."""
        self.cube.meet(SOLVED)
        await self.take(event='move', move='R', clock=1)
        self.assertEqual(self.sent, [])

        self.cube.send = self.send
        await self.take(event='move', move="R'", clock=2)
        self.assertEqual(
            self.sent, [('cube.move', {'move': "R'", 'clock': 2})],
        )
        followed = self.cube.followed
        self.assertEqual(followed and followed.facelets, SOLVED)

    async def test_daemon_gone(self) -> None:
        """The cube goes on without its daemon."""
        self.cube.meet(SOLVED)
        self.cube.send = AsyncMock(side_effect=DaemonGoneError('gone'))
        await self.take(event='move', move='R', clock=1)
        followed = self.cube.followed
        self.assertNotEqual(followed and followed.facelets, SOLVED)

    async def test_description(self) -> None:
        """A daemon that comes later learns the last battery level."""
        for level in (50, 49):
            await self.take(event='battery', level=level, charging_state=0)
        self.cube.send = self.send
        await self.cube.describe()
        self.assertEqual(
            [topic for topic, _ in self.sent], ['cube.link', 'cube.battery'],
        )
        self.assertEqual(self.sent[1][1]['level'], 49)

    async def test_rotations(self) -> None:
        """The turns of the whole cube are told, once it is known."""
        path = Path(__file__).parent / 'replays' / 'gan_gen2' / 'Y-UF.json'
        events = json.loads(path.read_text('utf-8'))
        self.cube.send = self.send

        for connected in (False, True):
            with self.subTest(connected=connected):
                self.cube.tracker = HoldTracker('UF')
                self.cube.described = {}
                self.sent.clear()
                if connected:
                    self.cube.meet(SOLVED)
                for event in events:
                    await self.take(**event)

                gyroscope = [
                    data['clock'] for topic, data in self.sent
                    if topic == 'cube.gyro'
                ]
                rotations = [
                    data for topic, data in self.sent
                    if topic == 'cube.rotation'
                ]
                self.assertEqual(
                    [data['move'] for data in rotations],
                    ['y'] if connected else [],
                )
                # Dated when it was done, ahead of the sample telling it
                for data in rotations:
                    self.assertGreater(data['clock'], gyroscope[0])
                    self.assertLess(data['clock'], gyroscope[-1])

    async def test_holds(self) -> None:
        """A hold is told when it changes, and to who comes later."""
        self.cube.meet(SOLVED)
        self.cube.send = self.send
        for index, hold in enumerate(('UF', 'UF', 'UR', 'UR')):
            await self.take(
                event='gyro', quaternion=HOLDS[hold].to_dict(),
                clock=index * SECOND, timestamp=0.0,
            )

        def told() -> list[dict[str, Any]]:
            return [
                data for topic, data in self.sent if topic == 'cube.hold'
            ]

        first = {'up': 'U', 'front': 'F', 'sure': False, 'clock': 0}
        last = {**first, 'front': 'R', 'clock': 2 * SECOND}
        self.assertEqual(told(), [first, last])

        self.sent.clear()
        await self.cube.describe()
        self.assertEqual(told(), [last])

    async def test_yaw(self) -> None:
        """A sample tells where the front is, and brings it back there."""
        self.cube.meet(SOLVED)
        self.cube.send = self.send
        # The sensor has its own idea of the front
        sensor = Quaternion.from_axis_angle(
            (0.0, 1.0, 0.0), math.radians(30.0),
        )
        for index, hold in enumerate(('UF', 'UR')):
            await self.take(
                event='gyro',
                quaternion=sensor.multiply(HOLDS[hold]).to_dict(),
                clock=index * SECOND, timestamp=0.0,
            )

        for (topic, data), hold in zip(
                [sent for sent in self.sent if sent[0] == 'cube.gyro'],
                ('UF', 'UR'), strict=True,
        ):
            with self.subTest(hold=hold):
                self.assertAlmostEqual(data['yaw'], 30.0)
                seen = Quaternion.from_axis_angle(
                    (0.0, 1.0, 0.0), -math.radians(data['yaw']),
                ).multiply(Quaternion.from_dict_raw(data['quaternion']))
                self.assertLess(seen.angle_to(HOLDS[hold]), 0.1, topic)

        # The sample telling a rotation comes ahead of it
        self.assertEqual(
            [topic for topic, _ in self.sent[-3:]],
            ['cube.gyro', 'cube.rotation', 'cube.hold'],
        )

    async def test_yaw_learnt(self) -> None:
        """The front proven by a scramble goes with the next sample."""
        self.cube.meet(SOLVED)
        self.cube.send = self.send
        self.cube.orientation = 'UF'
        for index, hold in enumerate(('UF', 'UR')):
            await self.take(
                event='gyro', quaternion=HOLDS[hold].to_dict(),
                clock=index * SECOND, timestamp=0.0,
            )
        await self.cube.learn_hold('R U2')
        await self.take(
            event='gyro', quaternion=HOLDS['UR'].to_dict(),
            clock=2 * SECOND, timestamp=0.0,
        )

        yaws = [
            data['yaw'] for topic, data in self.sent if topic == 'cube.gyro'
        ]
        self.assertAlmostEqual(yaws[0], 0.0)
        self.assertAlmostEqual(abs(yaws[-1]), 90.0)

    async def test_learnt_hold(self) -> None:
        """Right moves on two axes prove the usual hold."""
        self.cube.meet(SOLVED)
        self.cube.send = self.send
        self.cube.orientation = 'UF'
        for index, hold in enumerate(('UF', 'UR')):
            await self.take(
                event='gyro', quaternion=HOLDS[hold].to_dict(),
                clock=index * SECOND, timestamp=0.0,
            )
        for applied in ('', 'R', 'R L2', 'R y'):
            await self.cube.learn_hold(applied)
            self.assertFalse(self.cube.tracker.sure, applied)

        await self.cube.learn_hold('R U2')
        self.assertEqual(self.cube.tracker.hold, 'UF')
        self.assertEqual(self.sent[-1], ('cube.hold', {
            'up': 'U', 'front': 'F', 'sure': True, 'clock': SECOND,
        }))

    async def test_battery(self) -> None:
        """The level told last is the one of the device."""
        for level in (50, 12):
            await self.take(event='battery', level=level, charging_state=1)
        self.assertEqual(self.cube.device['battery_level'], 12)
        self.assertEqual(self.cube.device['battery_state'], 1)

    async def test_unsolved(self) -> None:
        """A cube that is not solved is said so, a solved one is not."""
        cube = VCube()
        cube.rotate('R')
        for facelets, said in ((cube.state, True), (SOLVED, False)):
            with (
                    self.subTest(said=said),
                    patch('sys.stdout', StringIO()) as output,
            ):
                self.cube.meet(facelets)
            self.assertEqual(
                'not in solved state' in output.getvalue(), said,
            )

    async def test_event_of_no_topic(self) -> None:
        """What the daemon has no name for is not sent."""
        self.cube.send = self.send
        await self.take(event='nonsense')
        self.assertEqual(self.sent, [])

    async def test_move_before_the_state(self) -> None:
        """A move heard before the state of the cube goes, not followed."""
        self.cube.send = self.send
        self.assertIsNone(self.cube.followed)
        await self.take(event='move', move='R', clock=1)
        self.assertEqual([topic for topic, _ in self.sent], ['cube.move'])
        self.assertIsNone(self.cube.followed)

    async def test_state_told_again(self) -> None:
        """The state is taken once, the moves being followed since."""
        await self.take(event='facelets', facelets=SOLVED)
        await self.take(event='move', move='R', clock=1)
        followed = self.cube.followed
        await self.take(event='facelets', facelets=SOLVED)
        self.assertIs(self.cube.followed, followed)
        self.assertNotEqual(followed and followed.facelets, SOLVED)

    async def test_no_cube_to_consume(self) -> None:
        """Without a cube, there is nothing to follow."""
        self.assertIsNone(self.cube.bluetooth_queue)
        await self.cube.bluetooth_consumer()
        self.assertEqual(self.sent, [])


class TestScreen(unittest.TestCase):
    """The colors and the sounds of an attempt."""

    # Averages of a session, as the daemon tells them
    STATS: ClassVar[dict[str, Any]] = {
        'delta': -2 * 10 ** 9,
        'series': [{'kind': 'ao', 'size': 5, 'value': 11 * 10 ** 9}],
        'projections': [
            {
                'size': 5, 'best': 9 * 10 ** 9, 'worst': 12 * 10 ** 9,
                'target': 8 * 10 ** 9,
            },
            {'size': 12, 'best': None, 'worst': 0, 'target': 'any'},
        ],
    }

    @staticmethod
    def show_result(
            flag: str, records: list[dict[str, Any]],
    ) -> tuple[str, Mock]:
        """
        Show the result of a solve made on a cube.

        Returns:
            What is on screen, and the sounds.

        """
        client = build_client()
        client.info = {'name': 'default'}
        client.screen.counter = 7
        solve = client.build_solve({
            'date': 1, 'time': 10 ** 10, 'scramble': 'R U', 'flag': flag,
            'moves': "U'@0 R'@10000",
        }, 7)
        with (
                patch('term_timer.client.screen.SOUND_PLAYER') as sounds,
                patch.object(
                    client.screen, 'analysis_line',
                    return_value=Figures(
                        [('2 HTM', 'htm')], 'Analysis', 'http://page',
                    ),
                ),
                patch('sys.stdout', StringIO()) as output,
        ):
            client.screen.result_line(solve, TestScreen.STATS, records)

        return output.getvalue(), sounds

    def test_result(self) -> None:
        """The time comes with its averages, its records and what follows."""
        shown, sounds = self.show_result('', [
            {'kind': 'single', 'value': 10 ** 10, 'previous': 12 * 10 ** 9},
            {'kind': 'ao5', 'value': 11 * 10 ** 9, 'previous': 13 * 10 ** 9},
        ])
        self.assertEqual([line.rstrip() for line in shown.splitlines()], [
            '# Solve #7, result',
            'Duration   00:10.000',
            'Gap        -2.00',
            'Ao5        00:11.000',
            'Record     New PB! 00:10.000 -2.00 was 00:12.000',
            'Record     Best Ao5 00:11.000 -2.00 was 00:13.000',
            'Analysis   2 HTM',
            'Next Ao5   00:09.000 to 00:12.000, PB ≤ 00:08.000',
            'Next Ao12  — to DNF, PB any',
            'Analysis   http://page',
        ])
        sounds.solve_success.assert_called_once_with()
        sounds.solve_failed.assert_not_called()

    def test_failure(self) -> None:
        """A DNF has its line and its sound, and no average."""
        shown, sounds = self.show_result('DNF', [])
        self.assertIn('DNF (00:10.000)', shown)
        self.assertIn('http://page', shown)
        self.assertNotIn('Ao5', shown)
        sounds.solve_failed.assert_called_once_with()
        sounds.solve_success.assert_not_called()

    def test_failure_on_a_cube(self) -> None:
        """Its page is given, in a free play too, and nothing is judged."""
        for arguments, page in (
                ((), 'Analysis  http://'), (('-f',), 'alg.cubing.net  https'),
        ):
            client = build_client(*arguments)
            client.info = {'name': 'default'}
            solve = client.build_solve({
                'date': 1, 'time': 10 ** 10, 'scramble': 'R U F2 L D',
                'flag': 'DNF', 'moves': "U'@0 R'@4000 L@10000",
            }, 7)
            with (
                    self.subTest(arguments),
                    patch('term_timer.interface.sounds.SoundPlayer.post'),
                    patch('sys.stdout', StringIO()) as output,
            ):
                client.screen.result_line(solve, self.STATS, [])
            shown = output.getvalue()
            self.assertIn('DNF (00:10.000)', shown)
            self.assertIn(page, shown)
            for absent in ('missed', 'Grade', 'Ao5', 'cannot be analysed'):
                self.assertNotIn(absent, shown)

    def test_verdict_of_a_race(self) -> None:
        """The last step only says who won, several being left or not."""
        screen = SolveScreen(parse('-o', 'UF'))
        screen.init_step_tracking()
        screen.target = 3 * 10 ** 9 + 1
        for index in range(3):
            screen.steps.append({
                'name': 'OLL', 'index': index, 'time': (index + 1) * 10 ** 9,
                'delta': 10 ** 9, 'htm': 5, 'ghost': (index + 1) * 10 ** 9 + 1,
            })
        with patch('term_timer.client.screen.SOUND_PLAYER'), \
                patch('term_timer.interface.stopwatch.SOUND_PLAYER') as sounds:
            screen.check_and_print_steps(3 * 10 ** 9, 'timing', final=True)
        self.assertEqual(sounds.solve_step_ahead.call_count, 2)
        lines = draw_running(
            screen.running(3 * 10 ** 9), current_theme(), 100,
        )
        self.assertEqual(
            ['WIN' in str(line) for line in lines], [True] + [False] * 4,
        )

    def test_color_applied(self) -> None:
        """What follows a mistake is a mistake."""
        screen = SolveScreen(parse('-o', 'UF'))
        screen.scramble_oriented = parse_moves("R U R' U'")
        self.assertEqual(
            screen.color_applied(parse_moves('R U R F D')).replace(
                HARD_SPACE, ' ',
            ),
            '[text]R[/text] [text]U[/text] '
            '[bold caution]R ▲[/bold caution] '
            '[bold bad]F[/bold bad] [bold bad]D[/bold bad]',
        )

    def test_color_of_the_last_move(self) -> None:
        """It stands out, half of a double move being no mistake yet."""
        screen = SolveScreen(parse('-o', 'UF'))
        screen.scramble_oriented = parse_moves('R U2')
        for moves, expected in (
                ('R', '[bold text]R[/bold text]'),
                ('R U', '[text]R[/text] [bold caution]U[/bold caution]'),
                ('R U2', '[text]R[/text] [bold text]U2[/bold text]'),
                # The colour is enough for another face
                ('U2 F', '[bold bad]U2[/bold bad] [bold bad]F[/bold bad]'),
                ('', ''),
        ):
            with self.subTest(moves):
                self.assertEqual(
                    screen.color_applied(parse_moves(moves)).replace(
                        HARD_SPACE, ' ',
                    ), expected,
                )

    def test_sounds_of_a_scramble(self) -> None:
        """A mistake is heard once, and never when it is corrected."""
        for scramble, moves, misoriented, missed, scrambled in (
                # Through the double move, or undone
                ("R'", 'R R R', 1, 0, True), ("R'", "R R' R'", 1, 0, True),
                # Half of a double move is on its way
                ('R2', 'R R', 0, 0, True), ('R2', "R' R'", 0, 0, True),
                ("R' U'", 'R R R U U U', 2, 0, True),
                ('U', 'R', 0, 1, False),
                # Coming back to a mistake already heard
                ("R'", "R U F F' U'", 1, 2, False),
        ):
            with (
                    self.subTest(scramble=scramble, moves=moves),
                    patch('term_timer.client.screen.SOUND_PLAYER') as sounds,
            ):
                screen = SolveScreen(parse('-o', 'UF'))
                screen.scramble_oriented = parse_moves(scramble)
                progress = ScrambleProgress(
                    screen.scramble_oriented, lambda algorithm: algorithm,
                )
                target = VCube(size=3)
                target.rotate(scramble)
                cube = FollowedCube(SOLVED)

                with SCREEN.console.capture():
                    for index, move in enumerate(moves.split()):
                        cube.follow(move)
                        progress.follow(Move(f'{ move }@{ index * 1000 }'))
                        screen.progress_line(progress.report(
                            complete=cube.reached(target.state),
                        ))

                self.assertEqual(
                    (
                        sounds.cube_move_misoriented.call_count,
                        sounds.cube_move_missed.call_count,
                        sounds.solve_scrambled.called,
                    ),
                    (misoriented, missed, scrambled),
                )

    def test_cube_held_wrong(self) -> None:
        """The rotation stays once undone, until the move asked is done."""
        scramble = "U F2 R D'"
        cube = VCube()
        cube.rotate(scramble)
        data = {
            'scramble': scramble, 'oriented': scramble, 'index': 1,
            'facelets': cube.state, 'cube_size': 3,
        }
        screen = SolveScreen(parse('-o', 'UF'))
        screen.bluetooth_interface = Mock()
        window = Window(columns=100)

        def corrections(*moves: str) -> list[str]:
            """
            Apply moves on a new scramble.

            Returns:
                What is suggested after each of them, on the screen.

            """
            progress = ScrambleProgress(
                parse_moves(scramble), lambda algorithm: algorithm,
            )
            screen.scramble_line(data)
            found = []
            for index, move in enumerate(moves):
                progress.follow(Move(f'{ move }@{ index * 1000 }'))
                screen.progress_line(progress.report(complete=False))
                if screen.applying is None:
                    self.fail('the scramble left the screen')
                correction = screen.applying.correction
                shown = '\n'.join(window.emulator.visible)
                self.assertIs('Cube held wrong?' in shown, bool(correction))
                self.assertIs('Apply the scramble' in shown, not correction)
                found.append(correction)
            screen.close_scramble('skipped')

            return found

        with patch('term_timer.client.screen.SOUND_PLAYER'), pinned(window):
            for moves, expected in (
                    # Undone, then right from the first half of a double move
                    ("U L L' F F", ['', 'y', 'y', '', '']),
                    # Another mistake after it, taken back
                    ("U L B B'", ['', 'y', '', 'y']),
                    # The wrong way is no wrong hold
                    ("U F F R'", ['', '', '', '']),
                    # The next scramble starts without the former rotation
                    ('L', ["z'"]), ('U', ['']),
            ):
                with self.subTest(moves):
                    self.assertEqual(corrections(*moves.split()), expected)

    def test_scramble_measured(self) -> None:
        """The figures of the daemon are shown, an old one having none."""
        scramble = 'R U'
        cube = VCube()
        cube.rotate(scramble)
        screen = SolveScreen(parse('-o', 'UF'))
        screen.bluetooth_interface = Mock()
        window = Window(columns=100)
        progress = {
            'applied': scramble, 'next': '', 'done': 2, 'total': 2,
            'status': 'complete',
        }

        with patch('term_timer.client.screen.SOUND_PLAYER'), pinned(window):
            for index, (figures, expected) in enumerate((
                    ({}, ' scrambled ─'),
                    (
                        {'time': 4 * 10 ** 9, 'qtm': 10},
                        ' scrambled · 00:04.000 · 2.50 TPS ',
                    ),
            ), 1):
                with self.subTest(expected):
                    screen.scramble_line({
                        'scramble': scramble, 'oriented': scramble,
                        'index': index, 'facelets': cube.state,
                        'cube_size': 3,
                    })
                    screen.progress_line(progress | figures)
                    self.assertIn(expected, '\n'.join(
                        window.emulator.visible,
                    ).replace(HARD_SPACE, ' '))

    def test_failed_analysis(self) -> None:
        """A solve that cannot be analysed still has its time."""
        client = build_client()
        client.info = {'name': 'default'}
        solve = client.build_solve({
            'date': 1, 'time': 10 ** 9, 'scramble': 'R U',
            'moves': "U'@0 R'@1000",
        }, 1)
        with (
                patch('term_timer.interface.sounds.SoundPlayer.post'),
                patch.object(
                    client.screen, 'analysis_line', side_effect=ValueError,
                ),
                patch('sys.stdout', StringIO()) as output,
                self.assertLogs('term_timer.client.screen', 'ERROR'),
        ):
            client.screen.result_line(
                solve, {'delta': None, 'series': [], 'projections': []}, [],
            )
        self.assertIn('cannot be analysed', output.getvalue())
        self.assertIn('00:01.000', output.getvalue())

    def test_say_nothing_more(self) -> None:
        """A sentence goes without a light."""
        screen = build_client().screen
        with patch.object(screen, 'write_lines') as write:
            screen.say('Hello', None)
        draw, plain = write.call_args.args
        self.assertEqual(draw(current_theme(), 80), ['Hello'])
        self.assertEqual(plain(), ['Hello'])


class TestSolveClient(unittest.IsolatedAsyncioTestCase):
    """What the client asks, and what it takes back."""

    @staticmethod
    async def press(
            client: SolveClient, char: str, clock: int = 10,
    ) -> list[tuple[str, dict[str, Any]]]:
        """
        Press a key.

        Returns:
            What it asked to the daemon.

        """
        await client.on_key(Key(char, clock))

        return commands(client)

    async def test_key_pressed_too_early(self) -> None:
        """A key typed before a question does not answer it."""
        client = build_client()
        client.state = 'saving'
        client.accepts = {'attempt.settle': ['save']}
        client.asked = 11
        self.assertEqual(await self.press(client, ' '), [])

    async def test_one_key_starts_without_inspection(self) -> None:
        """Both commands carry the date of the key."""
        for countdown, count in (('0', 2), ('15', 1)):
            with self.subTest(countdown):
                client = build_client('-i', countdown)
                client.state = 'scrambling'
                client.accepts = {'attempt.scrambled': []}
                asked = await self.press(client, ' ')
                self.assertEqual(len(asked), count)
                self.assertEqual({args['clock'] for _, args in asked}, {10})

    async def test_verdict_not_offered(self) -> None:
        """On a cube a D is any key: the cube says what is a DNF."""
        client = build_client()
        client.state = 'saving'
        client.accepts = {'attempt.settle': ['save', 'discard']}
        self.assertEqual(
            await self.press(client, 'd'),
            [('attempt.settle', {'verdict': 'save', 'then': 'next'})],
        )

    async def test_refusal(self) -> None:
        """A key too late says nothing, a full disk does."""
        client = build_client()
        for code, said in (
                (ErrorCode.WRONG_STATE, False),
                (ErrorCode.STORAGE_FAILED, True),
        ):
            with self.subTest(code.name):
                client.daemon.request = AsyncMock(  # type: ignore[method-assign]
                    side_effect=ProtocolError(code, 'No space left'),
                )
                with SCREEN.console.capture() as capture:
                    await client.ask('attempt.settle')
                self.assertEqual('No space left' in capture.get(), said)

    def test_remaining(self) -> None:
        """What was done is not asked again."""
        client = build_client('3', scrambles=['R', 'U', 'F'])
        client.attempts, client.scrambles_used = 1, 2
        request = client.remaining or {}
        self.assertEqual(request['solves'], 2)
        self.assertEqual(request['scrambles'], ['F'])

        client.attempts = 3
        self.assertIsNone(client.remaining)
        client.attempts, client.scrambles_used = 1, 3
        self.assertIsNone(client.remaining)

    def test_session_of_another_command(self) -> None:
        """Only a session without a pilot, asked the same way, is ours."""
        client = build_client('5', '-i', '15')
        client.sid = ''
        info: dict[str, Any] = {
            'kind': 'solve', 'cube_size': 3, 'free_play': False,
            'pilot': None,
            'options': {
                'solves': 5, 'countdown': client.options.countdown,
                'method': client.options.method,
                'orientation': client.request['orientation'],
                'show_steps': client.options.show_steps,
            },
        }

        def ours(**changes: Any) -> bool:  # ruff: ignore[any-type]
            return client.is_ours({'sid': 's1', 'snapshot': {
                'session.info': {**info, **changes},
            }})

        self.assertTrue(ours())
        self.assertFalse(ours(pilot='c1'))
        self.assertFalse(ours(kind='daily'))
        self.assertFalse(ours(cube_size=4))
        self.assertFalse(ours(options={**info['options'], 'solves': 6}))

    def test_date_of_another_clock(self) -> None:
        """Another machine does not share this clock."""
        # A machine up for a few minutes, less than the reach, and for weeks
        for now in (368 * SECOND, 1000 * CLOCK_REACH):
            with (
                    self.subTest(now=now),
                    patch('term_timer.client.solve.time') as clock,
            ):
                clock.perf_counter_ns.return_value = now
                self.assertEqual(SolveClient.local_date(now - 5), now - 5)
                for foreign in (None, now * 1000, now - CLOCK_REACH):
                    self.assertEqual(SolveClient.local_date(foreign), now)

    async def test_flag_changes_the_figures(self) -> None:
        """A solve flagged at its decision counts as such in the summary."""
        client = build_client()
        client.info = {'name': 'default'}
        client.pending = client.build_solve(
            {'date': 1, 'time': 10 ** 9, 'scramble': 'R'}, 4,
        )
        self.assertEqual(client.pending.final_time, 10 ** 9)
        with (
                SCREEN.console.capture(),
                patch('term_timer.client.solve.SOUND_PLAYER'),
        ):
            await client.on_solve({'flag': '+2'})
        self.assertEqual(client.solves[0].final_time, 3 * 10 ** 9)
        self.assertEqual(client.solves[0].solve_id, 4)

    async def test_deleted_elsewhere(self) -> None:
        """An attempt its file lost is made, and not in the summary."""
        client = build_client()
        client.info = {'name': 'default'}
        client.pending = client.build_solve(
            {'date': 1, 'time': 10 ** 9, 'scramble': 'R'}, 4,
        )
        with SCREEN.console.capture() as capture:
            await client.on_cancel({'counter': 4, 'reason': 'deleted'})
        self.assertIn('deleted elsewhere', capture.get())
        self.assertEqual((client.attempts, client.scrambles_used), (1, 1))
        self.assertEqual(client.solves, [])

    async def test_verdicts(self) -> None:
        """Each decision is said, with the time it leaves."""
        for stopped, flag, words in (
                ('', '', '● Solve #4 saved  00:10.000 -2.00'),
                ('', '+2', '▲ Solve #4 marked as +2  00:12.000'),
                ('', 'DNF', '✕ Solve #4 marked as DNF'),
                ('DNF', 'DNF', '✕ Solve #4 saved as DNF'),
                # Taken back by another client before the decision
                ('DNF', '', '● Solve #4 kept  00:10.000'),
        ):
            client = build_client()
            client.info = {'name': 'default'}
            client.screen.counter = 4
            client.stats = TestScreen.STATS
            data = {'date': 1, 'time': 10 ** 10, 'scramble': 'R'}
            client.pending = client.build_solve(
                {**data, 'flag': stopped}, 4,
            )
            console = Console(
                width=80, force_terminal=True, color_system=None,
                file=StringIO(),
            )
            with (
                    self.subTest(stopped=stopped, flag=flag),
                    patch('term_timer.client.solve.SOUND_PLAYER'),
                    patch.object(SCREEN, 'console', console),
                    console.capture() as capture,
            ):
                await client.on_solve({**data, 'flag': flag})
            self.assertEqual(capture.get().strip(), words)

    async def test_attempts_taken_back(self) -> None:
        """An attempt thrown away or made again is said so."""
        for reason, words in (
                ('discarded', 'Solve #4 discarded'),
                ('retried', 'Solve #4 discarded, the same scramble comes back'),
        ):
            client = build_client()
            client.screen.counter = 4
            with (
                    self.subTest(reason),
                    patch('term_timer.client.solve.SOUND_PLAYER') as sounds,
                    SCREEN.console.capture() as capture,
            ):
                await client.on_cancel({'counter': 4, 'reason': reason})
            self.assertEqual(capture.get().strip(), words)
            sounds.save_discarded.assert_called_once_with()

    async def test_awake_while_solving(self) -> None:
        """The screen stays on from the first scramble to the end."""
        client = build_client()
        held: list[bool] = []
        awake = MagicMock()

        def look() -> None:
            held.append(
                awake.__enter__.called and not awake.__exit__.called,
            )

        async def last_step() -> None:  # ruff: ignore[unused-async]
            look()
            client.reason = 'closed'

        async def arrive() -> None:  # ruff: ignore[unused-async]
            look()
            client.put(last_step)

        with (
                patch(
                    'term_timer.client.solve.keep_awake', return_value=awake,
                ),
                patch.multiple(
                    client, reach=AsyncMock(), enter=AsyncMock(),
                    connect_cube=AsyncMock(), arrive_or_return=arrive,
                    summarize=AsyncMock(), leave=AsyncMock(),
                ),
        ):
            self.assertEqual(await client.live(), 0)
        self.assertEqual(held, [True, True])
        awake.__exit__.assert_called_once()

    async def test_gyroscope_option(self) -> None:
        """What -g asks for goes to the cube, its absence too."""
        for arguments, wanted in (((), None), (('-g',), not USE_GYROSCOPE)):
            with self.subTest(arguments):
                client = build_client(*arguments)
                connect = AsyncMock(return_value=True)
                with patch.object(client.cube, 'connect', connect):
                    self.assertTrue(await client.look_for_cube())
                self.assertIs(
                    connect.call_args.kwargs['use_gyroscope'], wanted,
                )

    def test_free_play_announced(self) -> None:
        """Whoever plays for free is told that nothing is kept."""
        for arguments, said in (((), False), (('-f',), True)):
            with self.subTest(arguments), SCREEN.console.capture() as capture:
                self.assertTrue(build_client(*arguments).announce())
            self.assertEqual('will not be recorded' in capture.get(), said)

    async def test_cube_lost(self) -> None:
        """A cube gone is heard, and seen."""
        client = build_client()
        with (
                patch('term_timer.client.solve.SOUND_PLAYER') as sounds,
                SCREEN.console.capture() as capture,
        ):
            await client.on_cube_lost()
        sounds.cube_disconnected.assert_called_once_with()
        self.assertIn('The cube is gone', capture.get())
        self.assertTrue(client.waiting)

    async def test_cube_lost_on_the_way(self) -> None:
        """Lost before the session starts, it is not given up for all that."""
        for needed, size, asked in (
                (True, '3', []),
                (False, '3', ['source.detach']),
                (True, '4', ['source.detach']),
        ):
            with self.subTest(needed=needed, size=size):
                client = build_client('-c', size)
                client.cube.needed = needed
                client.daemon.events.put_nowait({
                    'topic': 'session.state', 'sid': 's1',
                    'data': {'state': 'init'},
                })
                with (
                        patch.object(client, 'hear'),
                        patch.object(client, 'restore'),
                ):
                    await client.arrive()
                self.assertEqual(
                    [name for name, _ in commands(client)], asked,
                )

    async def test_history_unreachable(self) -> None:
        """A daemon gone at the end still leaves a summary."""
        client = build_client()
        client.info = {'name': 'default'}
        client.daemon.request = AsyncMock(  # type: ignore[method-assign]
            side_effect=DaemonGoneError('gone'),
        )
        with SCREEN.console.capture() as capture:
            self.assertEqual(await client.earlier_solves(), [])
        self.assertIn('out of reach', capture.get())

    def test_request_is_json(self) -> None:
        """Every option goes through the wire, orientation resolved."""
        request = session_request(parse('-o', 'auto'), '', [])
        self.assertNotEqual(request['orientation'], 'auto')
        self.assertEqual(json.loads(json.dumps(request)), request)


class AccidentsTestCase(unittest.IsolatedAsyncioTestCase):
    """A client whose sentences are listened to."""

    def setUp(self) -> None:
        """Take a client, hearing neither the sounds nor the daemon."""
        self.client = build_client()
        self.client.info = {'name': 'default'}
        sounds = patch('term_timer.client.solve.SOUND_PLAYER')
        self.sounds = sounds.start()
        self.addCleanup(sounds.stop)
        self.said: list[str] = []
        say = patch.object(
            self.client.screen, 'say',
            side_effect=lambda text, *_: self.said.append(text),
        )
        say.start()
        self.addCleanup(say.stop)

    def refuse(self, error: Exception) -> None:
        """Have the daemon answer everything with an error."""
        self.client.daemon.request = AsyncMock(  # type: ignore[method-assign]
            side_effect=error,
        )

    def tell(self, topic: str, **data: Any) -> None:  # ruff: ignore[any-type]
        """Have the daemon tell something."""
        self.client.daemon.events.put_nowait(
            {'topic': topic, 'sid': 's1', 'data': data},
        )


class TestSession(AccidentsTestCase):
    """What goes wrong around a session, and what is said of it."""

    async def test_no_terminal(self) -> None:
        """Without a terminal there is no session."""
        with patch('sys.stdin') as stdin:
            stdin.isatty.return_value = False
            self.assertEqual(await self.client.run(), 1)
        self.assertEqual(self.said, ['A solving session needs a terminal.'])

    async def test_not_proceeding(self) -> None:
        """A session with nothing to do connects no cube."""
        connect = AsyncMock()
        with patch.multiple(
                self.client, reach=AsyncMock(), enter=AsyncMock(),
                announce=Mock(return_value=False), connect_cube=connect,
        ):
            self.assertEqual(await self.client.live(), 1)
        connect.assert_not_called()

    async def test_daemon_gone_as_it_opens(self) -> None:
        """A daemon leaving without a word is told as such."""
        self.client.daemon.events.put_nowait(None)
        with self.assertRaisesRegex(LaunchError, 'see its log'):
            self.client.read_info()

    async def test_last_word(self) -> None:
        """Only the last word on each topic is kept."""
        self.client.snapshot = {'session.progress': {'done': 3}}
        self.tell('session.scramble', scramble='R')
        self.tell('session.scramble', scramble='U')
        self.tell('daemon.stopping', restart=True)
        self.client.drain()
        self.assertTrue(self.client.stopping and self.client.restarting)
        self.assertEqual(
            self.client.snapshot['session.scramble'], {'scramble': 'U'},
        )
        self.assertNotIn('session.progress', self.client.snapshot)

    async def test_terminal_gone_while_leaving(self) -> None:
        """The session is closed, even if nothing can be drawn."""
        with (
                patch.object(
                    self.client, 'take_leave', AsyncMock(side_effect=OSError),
                ),
                patch.object(self.client.screen, 'still', AsyncMock()),
                self.assertLogs('term_timer.client.solve', 'INFO') as logs,
        ):
            await self.client.leave()
        self.assertIn('Nothing can be drawn', logs.output[0])
        self.assertTrue(self.client.leaving)

    async def test_session_taken_by_another(self) -> None:
        """A session taken meanwhile is not taken back, another is opened."""
        self.client.daemon.welcome = {'sessions': [{'sid': 's9'}]}
        self.refuse(ProtocolError(ErrorCode.WRONG_STATE, 'Taken'))
        with (
                patch.object(self.client, 'is_ours', return_value=True),
                self.assertRaises(ProtocolError),
        ):
            await self.client.enter()
        self.assertFalse(self.client.taken_back)
        self.assertEqual(
            [name for name, _ in commands(self.client)],
            ['session.pilot', 'session.open'],
        )

    def test_whose_session(self) -> None:
        """One left here is known by its name, a replay takes none back."""
        session = {'sid': 's1', 'snapshot': {}}
        self.assertTrue(self.client.is_ours(session))
        self.assertFalse(self.client.is_ours({**session, 'sid': 's2'}))
        self.client.sid = ''
        self.client.replaying = True
        self.assertFalse(self.client.is_ours(session))

    def test_unsaved_attempt_of_a_lost_session(self) -> None:
        """Whoever lost a solve is told so."""
        self.client.pending = self.client.build_solve(
            {'date': 1, 'time': SECOND, 'scramble': 'R'}, 4,
        )
        self.client.close_books()
        self.assertEqual(self.said, ['The last solve could not be saved.'])
        self.assertEqual(self.client.solves, [])

    async def test_arriving(self) -> None:
        """Over already, or gone meanwhile, a session is not arrived in."""
        arrive, gone = AsyncMock(side_effect=DaemonGoneError('x')), AsyncMock()
        with patch.multiple(self.client, arrive=arrive, on_gone=gone):
            await self.client.arrive_or_return()
            gone.assert_awaited_once_with()

            self.client.reason = 'closed'
            await self.client.arrive_or_return()
        arrive.assert_awaited_once_with()

    async def test_restored_at_its_end(self) -> None:
        """A session that ended meanwhile is not drawn any further."""
        self.client.snapshot = {
            'session.state': {'state': 'saving', 'counter': 3},
            'session.info': {}, 'session.stats': {},
            'session.end': {'reason': 'closed'},
        }
        with patch.object(self.client, 'on_end', AsyncMock()) as end:
            await self.client.restore()
        end.assert_awaited_once_with({'reason': 'closed'})
        self.assertIsNone(self.client.pending)

    def test_events_of_others(self) -> None:
        """Neither another session nor an unknown topic is followed."""
        for sid, topic in (('s2', 'session.state'), ('s1', 'cube.gyro')):
            self.client.dispatch({'sid': sid, 'topic': topic, 'data': {}})
        self.assertTrue(self.client.inbox.empty())

    async def test_daemon_gone(self) -> None:
        """Nobody looks for the daemon once the session is over."""
        self.refuse(DaemonGoneError('gone'))
        await self.client.ask('attempt.stop')

        self.client.leaving = True
        await self.client.on_gone()
        self.assertEqual(self.client.reason, 'gone')
        await self.client.on_gone()
        self.assertEqual(self.said, [])

    async def test_daemon_that_keeps_leaving(self) -> None:
        """A daemon gone again and again is given up."""
        reach = AsyncMock(side_effect=DaemonGoneError('gone'))
        with (
                patch.object(self.client, 'reach', reach),
                patch.object(self.client.daemon, 'close', AsyncMock()),
                self.assertRaisesRegex(LaunchError, 'keeps leaving'),
        ):
            await self.client.on_gone()
        self.assertEqual(reach.await_count, RETURNS)


class TestAttempts(AccidentsTestCase):
    """What goes wrong during an attempt, and with its cube."""

    async def test_cube_not_found(self) -> None:
        """The daemon is told that the search failed."""
        with (
                patch.object(
                    self.client.cube, 'connect', AsyncMock(return_value=False),
                ),
                patch.object(self.client.daemon, 'send', AsyncMock()) as send,
        ):
            self.assertFalse(await self.client.look_for_cube())
            self.assertEqual(
                [call.kwargs['reason'] for call in send.call_args_list],
                ['scanning', 'failed'],
            )

            # Before there is a session, there is nobody to tell
            self.client.sid = ''
            await self.client.tell_link('failed')
            self.assertEqual(send.call_count, 2)

    async def test_cube_not_attached(self) -> None:
        """A cube refused sends nothing to the daemon."""
        self.client.cube.followed = None
        await self.client.attach()
        self.assertEqual(commands(self.client), [])

        self.client.cube.followed = FollowedCube(SOLVED)
        self.refuse(ProtocolError(ErrorCode.WRONG_STATE, 'No'))
        with self.assertRaises(ProtocolError):
            await self.client.attach()
        self.assertIsNone(self.client.cube.send)

    async def test_cube_looked_for_again(self) -> None:
        """Found, it is attached; not found, the question comes back."""
        attach = AsyncMock(side_effect=DaemonGoneError('gone'))
        prompt = AsyncMock()
        for found, prompts in ((True, 0), (False, 1)):
            with self.subTest(found=found), patch.multiple(
                    self.client, attach=attach, prompt=prompt,
                    look_for_cube=AsyncMock(return_value=found),
            ):
                await self.client.replace_cube('b')
            attach.assert_awaited_once_with()
            self.assertEqual(prompt.await_count, prompts)

    async def test_keys(self) -> None:
        """A cube is given another scramble, and nothing is asked at rest."""
        self.client.state = 'init'
        await self.client.on_key(Key(' ', 10))
        self.assertEqual(commands(self.client), [])

        self.client.state = 'scrambling'
        await self.client.on_key(Key(' ', 10))
        self.assertEqual(commands(self.client), [('attempt.skip', {})])

    async def test_end_of_the_inspection(self) -> None:
        """It starts the solve, unless it is the one of a former attempt."""
        self.client.state, self.client.inspections = 'inspecting', 2
        await self.client.on_timeout(1)
        self.assertEqual(commands(self.client), [])

        await self.client.on_timeout(2)
        (command, args), = commands(self.client)
        self.assertEqual(command, 'attempt.start')
        self.assertEqual(args['cause'], 'timeout')

    async def test_inspection_taken_back(self) -> None:
        """An inspection already begun is not given its whole length."""
        with patch.object(self.client.screen, 'start_inspection') as start:
            self.client.inspect(15, time.perf_counter_ns() - 5 * SECOND)
            self.client.inspect(15, time.perf_counter_ns() - 60 * SECOND)
        first, second = (call.args[0] for call in start.call_args_list)
        self.assertTrue(9 < first <= 10, first)
        self.assertEqual(second, 0)

    async def test_result(self) -> None:
        """A solve that is in no file is told, once it is shown."""
        with patch.object(self.client.screen, 'result_line') as line:
            await self.client.show_result()
            line.assert_not_called()

            self.client.pending = self.client.build_solve(
                {'date': 1, 'time': SECOND, 'scramble': 'R'}, 4,
            )
            await self.client.show_result()
            line.assert_called_once()
        self.assertEqual(
            self.said, ['This solve is not saved, deciding tries again.'],
        )

    async def test_settled_without_a_word(self) -> None:
        """Neither a solve made elsewhere nor a free one is commented."""
        with patch.object(self.client.screen, 'verdict_line') as line:
            await self.client.on_solve({'flag': ''})
            self.assertEqual(self.client.attempts, 1)
            self.assertEqual(self.client.solves, [])

            self.client.options.free_play = True
            self.client.pending = self.client.build_solve(
                {'date': 1, 'time': SECOND, 'scramble': 'R'}, 4,
            )
            await self.client.on_solve({'flag': ''})
            self.assertEqual(len(self.client.solves), 1)
        line.assert_not_called()

    async def test_scramble_skipped(self) -> None:
        """A scramble passed is closed as such."""
        with patch.object(self.client.screen, 'close_scramble') as close:
            await self.client.on_cancel({'counter': 4, 'reason': 'skipped'})
        self.assertEqual(close.call_args_list[0].args, ('skipped',))

    async def test_crash(self) -> None:
        """A session that crashed ends the command on an error."""
        await self.client.on_end({'reason': 'crashed'})
        self.assertEqual(self.client.code, 1)
        self.assertIn('crashed in the daemon', self.said[0])
