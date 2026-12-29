"""
Tests for ``term-timer solve``, with real processes in a real terminal.

A client, a daemon, a keyboard and a cube: each of them is lost in turn,
at the worst moment. No solve that ended may be missing from the file,
and the terminal is given back as it was found.
"""
import json
import os
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from typing import Final

from term_timer.protocol.discovery import DaemonAddress
from term_timer.protocol.discovery import DaemonLock
from term_timer.protocol.discovery import read_address
from term_timer.tests.cube import CubeFile
from term_timer.tests.terminal import PROGRAM
from term_timer.tests.terminal import ROOT
from term_timer.tests.terminal import PseudoTerminal

CTRL_C: Final = '\x03'

SCRAMBLE: Final = "R U R' U'"

SOLUTION: Final = "U@0 R@100 U'@200 R'@300"

SAVE: Final = "R@0 R'@50"

# A replay whose link drops, the first time only, after the second move
# of the solve or in front of the decision
LOSING_CUBE: Final = """
import asyncio
import sys
from term_timer.bluetooth.replay import ReplayInterface

moment = sys.argv.pop(1)
play_moves = ReplayInterface.play_moves
lost = []

async def play(self, moves, gate=''):
    solving = self.timer.state == 'scrambled'
    if lost or not solving:
        return await play_moves(self, moves, gate)
    if moment == 'solving':
        moves = moves[:2]
    await play_moves(self, moves, gate)
    if moment == 'saving':
        await self.wait_for_state('saving')
        await asyncio.sleep(0.2)
    lost.append(True)
    self.client.is_connected = False
    self.handle_disconnection(self.client)
    await asyncio.Event().wait()

ReplayInterface.play_moves = play
from term_timer.scripts.timer import main
sys.exit(main())
"""

OLDER_DAEMON: Final = """
import sys
import term_timer.hosting.server as server
server.fingerprint = lambda: 'older'
from term_timer.daemon.__main__ import main
sys.exit(main())
"""


# A daemon of before the holds: it refuses what it does not know
FORMER_DAEMON: Final = """
import sys
import term_timer.hosting.server as server
server.CUBE_TOPICS = server.CUBE_TOPICS - {'cube.hold'}
from term_timer.daemon.__main__ import main
sys.exit(main())
"""


class ProcessTestCase(unittest.TestCase):
    """A home, its daemon and its terminals, gone at the end."""

    def setUp(self) -> None:
        """Prepare the home."""
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.addCleanup(self.kill_daemon)

    @property
    def address(self) -> DaemonAddress:
        """Where the daemon is."""
        address = read_address(self.home)
        if address is None:
            self.fail('No daemon')

        return address

    def kill_daemon(self) -> None:
        """Kill the daemon, if there is one."""
        address = read_address(self.home)
        if address is not None and not DaemonLock(self.home).free:
            os.kill(address.pid, signal.SIGKILL)

    def open_terminal(self, *arguments: str, **options: Any) -> PseudoTerminal:  # ruff: ignore[any-type]
        """
        Run a command in a terminal of its own.

        Returns:
            The terminal.

        """
        terminal = PseudoTerminal(
            list(arguments), self.home,
            XDG_CONFIG_HOME=str(self.home), **options,
        )
        self.addCleanup(terminal.close)

        return terminal

    def command(self, *arguments: str) -> None:
        """Run another command of term-timer, up to its end."""
        subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, *PROGRAM, *arguments],
            env={
                **os.environ,
                'TERM_TIMER_HOME': str(self.home),
                'TERM_TIMER_NO_BANNER': '1',
                'TERM_TIMER_UNIT': 'term-timer-test.service',
                'XDG_CONFIG_HOME': str(self.home),
            },
            check=True, timeout=20, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, cwd=ROOT,
        )


# What only the status bar of a session without a cube tells
BAR: Final = '⌨ keyboard'

# Before the time of an attempt that is over
RESULT: Final = 'Duration    '


class SolveTestCase(ProcessTestCase):
    """The same, solving."""

    # What follows the name of an attempt while it is scrambled
    scrambling = 'scrambling'

    def run_client(self, *arguments: str, **options: Any) -> PseudoTerminal:  # ruff: ignore[any-type]
        """
        Solve in a terminal.

        Returns:
            The terminal.

        """
        return self.open_terminal('solve', *arguments, **options)

    def replay(self, count: int = 1) -> str:
        """
        Write a replay solving the same scramble again and again.

        Returns:
            Its path.

        """
        path = self.home / 'replay.json'
        path.write_text(json.dumps({
            'device': {
                'name': 'Fake', 'hardware_version': '1',
                'software_version': '1', 'battery': 80,
            },
            'solves': [{
                'scramble': SCRAMBLE,
                'scramble_moves': "R@0 U@20 R'@40 U'@60",
                'solution': SOLUTION,
                'finish_moves': SAVE,
                'start_delay': 0.05, 'inspection': 0.05, 'save_delay': 0.05,
            }] * count,
        }), 'utf-8')

        return str(path)

    def solves(self) -> list[dict[str, Any]]:
        """
        Read the solves written.

        Returns:
            The solves, as they are stored.

        """
        path = self.home / 'solves' / '3x3x3.json'
        if not path.exists():
            return []

        solves: list[dict[str, Any]] = json.loads(path.read_text('utf-8'))

        return solves

    @property
    def flags(self) -> list[str]:
        """Flag of each solve written."""
        return [solve.get('flag', '') for solve in self.solves()]

    def start(self, terminal: PseudoTerminal, number: int) -> None:
        """Start an attempt by hand."""
        terminal.wait(f'#{ number }   { self.scrambling }')
        terminal.wait('any key Scrambled')
        time.sleep(0.1)
        terminal.press(' ')
        terminal.wait('Go Go Go:')
        time.sleep(0.1)

    def stop(self, terminal: PseudoTerminal, number: int) -> None:
        """Go through an attempt by hand, up to its decision."""
        before = terminal.text.count(RESULT)
        self.start(terminal, number)
        terminal.press(' ')
        terminal.wait(RESULT, count=before + 1)
        terminal.wait('Save & next')
        time.sleep(0.1)

    def end(self, terminal: PseudoTerminal, code: int = 0) -> None:
        """Check how the program ends."""
        self.assertEqual(terminal.leave(), code, terminal.text)
        self.assertTrue(terminal.clean, terminal.text)
        self.assertNotIn('Traceback', terminal.text)
        # Neither the keys nor the bar, and every row scrolls again
        self.assertNotIn('q Quit', terminal.text)
        self.assertNotIn(BAR, terminal.text)
        emulator = terminal.emulator
        self.assertEqual(
            (emulator.top, emulator.bottom), (0, emulator.rows - 1),
        )


class TestSolve(SolveTestCase):
    """What works when nothing is lost."""

    def test_replay(self) -> None:
        """A cube solves alone, and the daemon was started for it."""
        terminal = self.run_client('2', '--replay', self.replay(2))
        screen = terminal.wait('Session duration')
        self.end(terminal)

        self.assertEqual(
            [
                {**solve, 'date': 0} for solve in self.solves()
            ],
            [{
                'date': 0, 'time': 300_000_000, 'scramble': SCRAMBLE,
                'timer': 'Term-Timer', 'device': 'Fake', 'moves': SOLUTION,
            }] * 2,
        )
        self.assertEqual(screen.count(f'{ RESULT }00:00.300'), 2)
        self.assertIn('Solve #1 saved  00:00.300', screen)
        self.assertIn('Current round 3x3x3', screen)
        self.assertNotIn('older code', screen)

    def test_inspection_on_a_cube(self) -> None:
        """The first move ends the inspection, and is part of the solve."""
        terminal = self.run_client(
            '1', '-i', '5', '--replay', self.replay(),
        )
        terminal.wait('Inspection')
        self.end(terminal)
        self.assertEqual(self.solves()[0]['moves'], SOLUTION)

    def test_verdicts(self) -> None:
        """Each key says what it said."""
        terminal = self.run_client()
        for number, key in enumerate('d2', 1):
            self.stop(terminal, number)
            terminal.press(key)
        self.stop(terminal, 3)
        terminal.press('?')
        terminal.wait('Discard & retry')
        time.sleep(0.1)
        terminal.press('z')
        terminal.wait('Solve #3 discarded')
        self.start(terminal, 3)
        terminal.press(' ')
        time.sleep(0.3)
        terminal.press('k')
        self.end(terminal)
        self.assertEqual(self.flags, ['DNF', '+2'])

    def test_history(self) -> None:
        """The end of a session knows the solves before it."""
        (self.home / 'solves').mkdir()
        (self.home / 'solves' / '3x3x3.json').write_text(json.dumps([
            {'date': rank, 'time': rank * 10 ** 9, 'scramble': 'R U'}
            for rank in range(1, 1202)
        ]), 'utf-8')

        terminal = self.run_client()
        self.stop(terminal, 1202)
        terminal.press('q')
        screen = terminal.wait('Session duration')
        self.assertIn('default · 1202 solves', screen)
        self.end(terminal)

    def test_scrambles_of_a_file(self) -> None:
        """The session ends with its list."""
        (self.home / 'list.txt').write_text("R U\nR' F\n", 'utf-8')
        terminal = self.run_client('-l', str(self.home / 'list.txt'))
        for number in (1, 2):
            self.stop(terminal, number)
            terminal.press(' ')
        terminal.wait('All scrambles completed!')
        self.end(terminal)
        self.assertTrue(
            (self.home / 'solves' / '3x3x3-scrambles-list.json').exists(),
        )

    def test_impossible(self) -> None:
        """What the daemon refuses is said, and leaves no session."""
        terminal = self.run_client('-x', 'R U nothing')
        terminal.wait('Impossible scramble')
        self.end(terminal, 1)

    def test_older_daemon(self) -> None:
        """A daemon left on an older code is told, with what to do."""
        self.start_daemon(OLDER_DAEMON)
        terminal = self.run_client()
        terminal.wait('term-timer daemon restart')
        terminal.wait('any key Scrambled')
        time.sleep(0.1)
        terminal.press('q')
        self.end(terminal)

    def start_daemon(self, program: str) -> None:
        """
        Run a daemon that is not the usual one.

        Args:
            program: Its code.

        """
        daemon = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, '-c', program],
            env={**os.environ, 'TERM_TIMER_HOME': str(self.home)},
            cwd=ROOT, stdin=subprocess.DEVNULL,
        )
        self.addCleanup(daemon.wait)
        self.addCleanup(daemon.kill)
        deadline = time.monotonic() + 10
        while read_address(self.home) is None:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)

    def held_cube(self) -> tuple[PseudoTerminal, CubeFile]:
        """
        Solve with a cube whose gyroscope is followed.

        Returns:
            The terminal, and the cube.

        """
        (self.home / 'list.txt').write_text(f'{ SCRAMBLE }\n' * 3, 'utf-8')
        cube = CubeFile(self.home)
        terminal = self.run_client(
            '-l', str(self.home / 'list.txt'), '-o', 'DF', '-b',
            program=cube.program,
        )
        terminal.wait('scrambling')
        time.sleep(0.2)

        return terminal, cube

    @staticmethod
    def scramble(
            terminal: PseudoTerminal, cube: CubeFile, number: int,
    ) -> None:
        """Scramble that cube."""
        terminal.wait(f'#{ number }   scrambling')
        time.sleep(0.1)
        cube.turn(SCRAMBLE)
        time.sleep(0.3)

    def held_moves(self) -> list[str]:
        """
        Read the solves of that cube.

        Returns:
            Their moves, without a date.

        """
        path = self.home / 'solves' / '3x3x3-scrambles-list.json'

        return [
            ' '.join(
                move.split('@')[0] for move in solve['moves'].split()
            )
            for solve in json.loads(path.read_text('utf-8'))
        ]

    def test_holds(self) -> None:
        """Each solve opens with the hold the cube has, and no other."""
        terminal, cube = self.held_cube()
        cube.hold('DF')
        self.scramble(terminal, cube, 1)
        # Looked at, and kept a quarter turn away
        for hold in ('DR', 'DF', 'DL'):
            cube.hold(hold)
        cube.turn("U R U' R'")
        terminal.wait(RESULT)
        time.sleep(0.2)
        cube.turn("R R'")
        terminal.wait('Solve #1 saved')

        # Put down upside down: a U of the cube is above, and goes on
        cube.hold('UF')
        self.scramble(terminal, cube, 2)
        cube.turn("U R U' R'")
        terminal.wait(RESULT, count=2)
        time.sleep(0.2)
        cube.turn("U U'")
        terminal.wait('Solve #2 saved')

        cube.hold('DF')
        self.scramble(terminal, cube, 3)
        cube.turn('U R')
        time.sleep(0.2)
        cube.lose()
        terminal.wait('The cube is gone')
        time.sleep(0.2)
        terminal.press('q')
        self.end(terminal)

        self.assertEqual(
            self.held_moves(), ["y' U R U' R'", "z2 U R U' R'"],
        )

    def test_flip(self) -> None:
        """The cube turned upside down and back saves the solve."""
        terminal, cube = self.held_cube()
        cube.hold('DF')
        self.scramble(terminal, cube, 1)
        cube.turn("U R U' R'")
        terminal.wait(RESULT)
        time.sleep(0.2)
        cube.hold('UB')
        cube.hold('DF')
        terminal.wait('Solve #1 saved')
        terminal.wait('#2   scrambling')
        time.sleep(0.1)
        terminal.press('q')
        self.end(terminal)
        self.assertEqual(self.held_moves(), ["U R U' R'"])

    def test_former_daemon(self) -> None:
        """A daemon that knows no hold keeps the session going."""
        self.start_daemon(FORMER_DAEMON)
        terminal, cube = self.held_cube()
        cube.hold('DF')
        self.scramble(terminal, cube, 1)
        cube.turn("U R U' R'")
        terminal.wait('Save & next')
        time.sleep(0.1)
        cube.turn("R R'")
        terminal.wait('Solve #1 saved')
        time.sleep(0.1)
        terminal.press('q')
        self.end(terminal)
        self.assertEqual(self.held_moves(), ["U R U' R'"])


class TestLostCube(SolveTestCase):
    """A cube is out of battery, or out of reach."""

    def losing(self, moment: str, *arguments: str) -> PseudoTerminal:
        """
        Run a session whose cube leaves.

        Returns:
            Its terminal.

        """
        return self.run_client(
            *arguments, '--replay', self.replay(4),
            program=('-c', LOSING_CUBE, moment),
        )

    def test_solving(self) -> None:
        """The attempt is cancelled, and the cube found again."""
        terminal = self.losing('solving', '1')
        screen = terminal.wait('Look for the cube')
        self.assertIn('The cube is gone', screen)
        self.assertIn('The attempt is cancelled', screen)
        self.assertEqual(self.solves(), [])

        time.sleep(0.1)
        terminal.press(' ')
        terminal.wait(f'{ RESULT }00:00.300')
        self.end(terminal)
        self.assertEqual(self.solves()[0]['moves'], SOLUTION)

    def test_saving(self) -> None:
        """The solve is there, and the next one is made by hand."""
        terminal = self.losing('saving', '2')
        terminal.wait('The cube is gone')
        self.assertEqual(len(self.solves()), 1)

        time.sleep(0.1)
        terminal.press(' ')
        terminal.wait('Look for the cube')
        time.sleep(0.1)
        terminal.press('m')
        self.stop(terminal, 2)
        terminal.press('d')
        self.end(terminal)
        self.assertEqual(self.flags, ['', 'DNF'])

    def test_quit(self) -> None:
        """Nobody has to wait for a cube."""
        terminal = self.losing('solving')
        terminal.wait('Look for the cube')
        time.sleep(0.1)
        terminal.press('q')
        self.end(terminal)


class TestLostClient(SolveTestCase):
    """The program is killed, or told to leave."""

    def test_killed_and_back(self) -> None:
        """The same command finds its solve, waiting for its decision."""
        first = self.run_client()
        self.stop(first, 1)
        first.kill()
        self.assertEqual(self.flags, [''])

        second = self.run_client()
        second.wait('Session taken back')
        second.wait(RESULT)
        self.assertEqual(second.text.count(BAR), 1)
        second.wait('Save & next')
        time.sleep(0.1)
        second.press('d')
        self.stop(second, 2)
        second.press('q')
        self.end(second)
        self.assertEqual(self.flags, ['DNF', ''])

    def test_dumb_terminal(self) -> None:
        """Nothing is pinned there, and the time runs all the same."""
        terminal = self.run_client(TERM='dumb')
        terminal.wait('Solve #1 ')
        time.sleep(0.3)
        terminal.press(' ')
        terminal.wait('Go Go Go: 00:00.1')
        terminal.press(' ')
        terminal.wait('Save & next')
        terminal.press('q')
        self.end(terminal)
        self.assertNotIn('Go Go Go', terminal.text)
        self.assertEqual(self.flags, [''])

    def test_killed_for_another_session(self) -> None:
        """Another command does not touch the solve left behind."""
        first = self.run_client()
        self.stop(first, 1)
        first.kill()

        second = self.run_client('-f')
        second.wait('any key Scrambled')
        self.assertNotIn('taken back', second.text)
        time.sleep(0.1)
        second.press('q')
        self.end(second)
        self.assertEqual(self.flags, [''])

    def test_killed_while_solving(self) -> None:
        """An attempt timed by two clocks is not a solve."""
        first = self.run_client()
        self.start(first, 1)
        first.kill()

        second = self.run_client()
        second.wait('Session taken back')
        second.wait('Go Go Go:')
        time.sleep(0.1)
        second.press(' ')
        second.wait('The attempt is cancelled')
        self.stop(second, 1)
        second.press('q')
        self.end(second)
        self.assertEqual(self.flags, [''])

    def test_interrupted(self) -> None:
        """A Ctrl+C keeps what is done, wherever it comes."""
        for moment, done in (
                ('scrambling', 0), ('solving', 0), ('saving', 1),
        ):
            with self.subTest(moment):
                before = len(self.solves())
                terminal = self.run_client()
                if moment == 'scrambling':
                    terminal.wait('any key Scrambled')
                elif moment == 'solving':
                    self.start(terminal, before + 1)
                else:
                    self.stop(terminal, before + 1)
                terminal.press(CTRL_C)
                self.end(terminal)
                self.assertEqual(len(self.solves()), before + done)
                self.assertNotIn(
                    'taken back', self.other_session().text,
                )

    def other_session(self) -> PseudoTerminal:
        """
        Open and close a session, to see what was left.

        Returns:
            Its terminal.

        """
        terminal = self.run_client()
        terminal.wait('any key Scrambled')
        time.sleep(0.1)
        terminal.press('q')
        self.end(terminal)

        return terminal

    def test_terminated(self) -> None:
        """A signal is a Ctrl+C with another exit code."""
        terminal = self.run_client()
        self.stop(terminal, 1)
        terminal.signal(signal.SIGTERM)
        self.end(terminal, 128 + signal.SIGTERM)
        self.assertIn('Solve #1 saved', terminal.text)
        self.assertEqual(self.flags, [''])

    def test_window_closed(self) -> None:
        """The session does not outlive its window."""
        terminal = self.run_client()
        self.stop(terminal, 1)
        terminal.hang_up()
        self.assertEqual(terminal.process.wait(10), 128 + signal.SIGHUP)
        self.assertEqual(self.flags, [''])
        self.other_session()


class TestLostDaemon(SolveTestCase):
    """The daemon is killed, restarted or stopped."""

    def test_killed_while_saving(self) -> None:
        """The solve was written already, and the session goes on."""
        terminal = self.run_client('2')
        self.stop(terminal, 1)
        former = self.address.pid
        os.kill(former, signal.SIGKILL)
        terminal.wait('The last solve is saved')
        self.stop(terminal, 2)
        self.assertNotEqual(self.address.pid, former)
        terminal.press('d')
        screen = terminal.wait('Session duration')
        self.assertIn('default · 1/2 solves', screen)
        self.end(terminal)
        self.assertEqual(self.flags, ['', 'DNF'])

    def test_killed_while_solving(self) -> None:
        """The attempt is lost, and said to be."""
        terminal = self.run_client()
        self.start(terminal, 1)
        os.kill(self.address.pid, signal.SIGKILL)
        terminal.wait('The attempt under way is lost')
        self.start(terminal, 1)
        terminal.press(' ')
        terminal.wait(RESULT)
        terminal.wait('Save & next')
        time.sleep(0.1)
        terminal.press('q')
        self.end(terminal)
        self.assertEqual(self.flags, [''])

    def test_killed_with_a_cube(self) -> None:
        """The cube is given to the new daemon, as it stands."""
        terminal = self.run_client('2', '--replay', self.replay(3))
        terminal.wait('Solve #2   scrambling')
        os.kill(self.address.pid, signal.SIGKILL)
        terminal.wait('The daemon is gone')
        # Applied by now, or not
        terminal.wait('Solve #2 ', count=2)
        self.assertEqual(len(self.solves()), 1)
        time.sleep(0.2)
        terminal.press('q')
        self.end(terminal)

    def test_restarted(self) -> None:
        """An update of the code does not end the session."""
        terminal = self.run_client()
        self.stop(terminal, 1)
        former = self.address.pid
        self.command('daemon', 'restart', '--force')
        terminal.wait('The daemon restarts')
        self.stop(terminal, 2)
        self.assertNotEqual(self.address.pid, former)
        terminal.press('q')
        self.end(terminal)
        self.assertEqual(self.flags, ['', ''])

    def test_stopped(self) -> None:
        """A daemon stopped on purpose is not started again."""
        terminal = self.run_client()
        self.stop(terminal, 1)
        self.command('daemon', 'stop', '--force')
        terminal.wait('The daemon was stopped')
        self.end(terminal, 1)
        self.assertEqual(self.flags, [''])
        self.assertIsNone(read_address(self.home))
