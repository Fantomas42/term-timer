"""Tests for the parts of the terminal client, without a process."""
import json
import os
import pty
import termios
import time
import unittest
from argparse import Namespace
from typing import TYPE_CHECKING
from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import patch

from cubing_algs.move import Move
from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube

from term_timer.arguments import get_arguments
from term_timer.bluetooth.gyroscope import RotationDetector
from term_timer.client.connection import DaemonGoneError
from term_timer.client.cube import CubeSource
from term_timer.client.keyboard import Key
from term_timer.client.keyboard import Keyboard
from term_timer.client.request import session_request
from term_timer.client.screen import SolveScreen
from term_timer.client.solve import SolveClient
from term_timer.engine.cube import FollowedCube
from term_timer.engine.progress import ScrambleProgress
from term_timer.interface.console import console
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import ProtocolError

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
    assert isinstance(mock, AsyncMock)  # noqa: S101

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


class TestCubeSource(unittest.IsolatedAsyncioTestCase):
    """What the cube says goes to the daemon."""

    def setUp(self) -> None:
        """Hold a cube, solved."""
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.cube = CubeSource()
        self.cube.lost = self.fail
        self.detector = RotationDetector(0.5)

    async def send(self, topic: str, **data: Any) -> None:  # noqa: ANN401
        """Note what is sent."""
        self.sent.append((topic, data))

    async def take(self, **event: Any) -> None:  # noqa: ANN401
        """Give an event to the cube."""
        taken: EventDict = event  # type: ignore[assignment]
        await self.cube.take(taken, self.detector)

    async def test_moves(self) -> None:
        """A move is followed even when nobody hears it."""
        with patch.object(self.cube, 'console'):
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


class TestScreen(unittest.TestCase):
    """The colors and the sounds of an attempt."""

    def test_color_applied(self) -> None:
        """What follows a mistake is a mistake."""
        screen = SolveScreen(parse('-o', 'UF'))
        screen.scramble_oriented = parse_moves("R U R' U'")
        self.assertEqual(
            screen.color_applied(parse_moves('R U R F')),
            '[move]R[/move] [move]U[/move] [caution]R[/caution] '
            '[warning]F[/warning]',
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

                with console.capture():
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
                console.capture() as capture,
                self.assertLogs('term_timer.client.screen', 'ERROR'),
        ):
            client.screen.result_line(
                solve, {'delta': None, 'projections': []}, [],
            )
        self.assertIn('cannot be analysed', capture.get())
        self.assertIn('00:01.000', capture.get())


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
            with self.subTest(code):
                client.daemon.request = AsyncMock(  # type: ignore[method-assign]
                    side_effect=ProtocolError(code, 'No space left'),
                )
                with console.capture() as capture:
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

        def ours(**changes: Any) -> bool:  # noqa: ANN401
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
        now = time.perf_counter_ns()
        self.assertEqual(SolveClient.local_date(now - 5), now - 5)
        for foreign in (None, now * 1000, -now):
            self.assertGreaterEqual(SolveClient.local_date(foreign), now)

    async def test_flag_changes_the_figures(self) -> None:
        """A solve flagged at its decision counts as such in the summary."""
        client = build_client()
        client.info = {'name': 'default'}
        client.pending = client.build_solve(
            {'date': 1, 'time': 10 ** 9, 'scramble': 'R'}, 4,
        )
        self.assertEqual(client.pending.final_time, 10 ** 9)
        with (
                console.capture(),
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
        with console.capture() as capture:
            await client.on_cancel({'counter': 4, 'reason': 'deleted'})
        self.assertIn('deleted elsewhere', capture.get())
        self.assertEqual((client.attempts, client.scrambles_used), (1, 1))
        self.assertEqual(client.solves, [])

    async def test_history_unreachable(self) -> None:
        """A daemon gone at the end still leaves a summary."""
        client = build_client()
        client.info = {'name': 'default'}
        client.daemon.request = AsyncMock(  # type: ignore[method-assign]
            side_effect=DaemonGoneError('gone'),
        )
        with console.capture() as capture:
            self.assertEqual(await client.earlier_solves(), [])
        self.assertIn('out of reach', capture.get())

    def test_request_is_json(self) -> None:
        """Every option goes through the wire, orientation resolved."""
        request = session_request(parse('-o', 'auto'), '', [])
        self.assertNotEqual(request['orientation'], 'auto')
        self.assertEqual(json.loads(json.dumps(request)), request)
