"""
Tests for ``drill``, with real processes in a terminal.

A rep is written nowhere: what is at stake is the session, which goes on
when it can, and the reps already on the screen.
"""
import json
import os
import signal
import time
import unittest
from typing import Any
from typing import Final

from term_timer.daemon.options import daily_scramble
from term_timer.in_out import scramble_to_key
from term_timer.protocol.discovery import read_address
from term_timer.tests.cube import CubeFile
from term_timer.tests.cube import write_solves
from term_timer.tests.terminal import PseudoTerminal
from term_timer.tests.test_routine_process import DAILY
from term_timer.tests.test_routine_process import DAY
from term_timer.tests.test_routine_process import DRILL
from term_timer.tests.test_routine_process import SEXY
from term_timer.tests.test_routine_process import SOLVE
from term_timer.tests.test_routine_process import UNDO
from term_timer.tests.test_routine_process import RoutineTestCase
from term_timer.tests.test_solve_process import CTRL_C
from term_timer.tests.test_solve_process import RESULT
from term_timer.tests.test_solve_process import SCRAMBLE
from term_timer.tests.test_solve_process import SOLUTION
from term_timer.tests.test_solve_process import SolveTestCase
from term_timer.tests.test_train_process import CASE
from term_timer.tests.test_train_process import SECOND_NAME
from term_timer.tests.test_train_process import TRAIN
from term_timer.tests.test_train_process import TrainTestCase

READY: Final = 'any key Start'


class DrillTestCase(SolveTestCase):
    """An algorithm, by hand or on a cube."""

    def drill(self, *arguments: str, **options: Any) -> PseudoTerminal:  # ruff: ignore[any-type]
        """
        Drill in a terminal.

        Returns:
            The terminal.

        """
        return self.open_terminal('drill', SEXY, *arguments, **options)

    def drill_on_cube(self, *arguments: str) -> PseudoTerminal:
        """
        Drill on a cube, up to its first rep.

        Returns:
            The terminal.

        """
        self.cube = CubeFile(self.home)
        terminal = self.drill(
            *arguments, '-o', 'UF', '-b', program=self.cube.program,
        )
        terminal.wait(READY)
        time.sleep(0.1)

        return terminal

    @staticmethod
    def rep(terminal: PseudoTerminal, number: int) -> None:
        """Make a rep by hand."""
        terminal.wait(READY)
        time.sleep(0.1)
        terminal.press(' ')
        terminal.wait('Go Go Go:')
        time.sleep(0.1)
        terminal.press(' ')
        terminal.wait(f'#{ number:03d}  00:')
        time.sleep(0.1)


class TestDrill(DrillTestCase):
    """What works when nothing is lost."""

    def test_by_hand(self) -> None:
        """Two keys make a rep, and nothing is written."""
        terminal = self.drill()
        self.rep(terminal, 1)
        self.rep(terminal, 2)
        terminal.press('q')
        terminal.wait('Drill summary')
        self.end(terminal)
        self.assertFalse((self.home / 'solves' / '3x3x3.json').exists())
        self.assertFalse((self.home / 'trainings').exists() and any(
            (self.home / 'trainings').rglob('*.json'),
        ))

    def test_rotation(self) -> None:
        """The faces are read from the hold a rotation leads to."""
        self.cube = CubeFile(self.home)
        terminal = self.open_terminal(
            'drill', 'R x U', '-t', '2', '-o', 'UF', '-b',
            program=self.cube.program,
        )
        terminal.wait(READY)
        time.sleep(0.1)
        self.cube.hold('UF')
        for number, (above, hold) in enumerate((('F', 'FD'), ('D', 'DB')), 1):
            self.cube.turn('R')
            self.cube.hold(hold)
            self.cube.turn(above)
            terminal.wait(f'#{ number:03d}  00:')
        terminal.wait('Drill summary')
        self.end(terminal)

    def test_on_a_cube(self) -> None:
        """The reps follow each other without a key."""
        terminal = self.drill_on_cube('-t', '2')
        for number in (1, 2):
            self.cube.turn(SEXY)
            terminal.wait(f'#{ number:03d}  00:')
        screen = terminal.wait('Drill summary')
        self.end(terminal)
        # What is drilled is told once the cube is there
        self.assertLess(
            screen.index('Fake v1 connected'),
            screen.index('Execute the algorithm on the cube'),
        )
        self.assertEqual(screen.count('Rep       Time'), 1)

    def test_no_rep(self) -> None:
        """Nothing is told of a drill left before its first rep."""
        terminal = self.drill()
        terminal.wait(READY)
        time.sleep(0.1)
        terminal.press('q')
        self.end(terminal)
        for words in ('Execute the', 'Rep       Time', 'Drill summary'):
            self.assertNotIn(words, terminal.text)

    def test_bad_move(self) -> None:
        """A wrong move is shown, and is no failure."""
        terminal = self.drill_on_cube()
        self.cube.turn('R F')
        terminal.wait('Bad move: F expected U')
        self.end(terminal)

    def test_duration(self) -> None:
        """The session leaves by itself."""
        terminal = self.drill('-d', '1')
        self.rep(terminal, 1)
        self.end(terminal)

    def test_refused(self) -> None:
        """Nothing to drill is a failure."""
        for algorithm, message in (
                ('R', 'is too short.'), ('R Q', 'Q'),
        ):
            with self.subTest(algorithm):
                terminal = self.open_terminal('drill', algorithm)
                terminal.wait(message)
                self.end(terminal, 1)


class TestDrillLosses(DrillTestCase):
    """Each process is lost in turn."""

    def test_client_killed(self) -> None:
        """The same command goes on with the session."""
        first = self.drill()
        self.rep(first, 1)
        first.kill()

        second = self.drill()
        second.wait('Session taken back')
        self.rep(second, 2)
        second.press('q')
        self.end(second)

    def test_daemon_killed(self) -> None:
        """Another daemon goes on with the reps left."""
        terminal = self.drill('-t', '2')
        self.rep(terminal, 1)
        os.kill(self.address.pid, signal.SIGKILL)
        terminal.wait('starting it again')
        terminal.wait(READY)
        time.sleep(0.1)
        terminal.press(' ')
        terminal.wait('Go Go Go:')
        time.sleep(0.1)
        terminal.press(' ')
        terminal.wait('Drill summary')
        self.end(terminal)

    def test_daemon_stopped(self) -> None:
        """The drill ends with its daemon."""
        terminal = self.drill()
        self.rep(terminal, 1)
        self.command('daemon', 'stop', '--force')
        terminal.wait('The daemon was stopped')
        self.end(terminal, 1)
        self.assertIsNone(read_address(self.home))

    def test_cube_lost(self) -> None:
        """The rep under way is lost, the drill goes on by hand."""
        terminal = self.drill_on_cube('-t', '1')
        self.cube.turn('R U')
        terminal.wait('Go Go Go:')
        self.cube.lose()
        terminal.wait('Look for the cube')
        time.sleep(0.1)
        terminal.press('m')
        self.rep(terminal, 1)
        self.end(terminal)

    def test_interrupted(self) -> None:
        """A Ctrl+C leaves at once, without a word on the reps."""
        terminal = self.drill()
        self.rep(terminal, 1)
        self.rep(terminal, 2)
        terminal.press(CTRL_C)
        self.end(terminal)
        self.assertNotIn('Drill summary', terminal.text)


class TestEveryKindInRoutine(TrainTestCase, RoutineTestCase):
    """The five kinds of session, one after the other."""

    def test_one_cube(self) -> None:
        """They hand the same cube to each other, connected once."""
        key = scramble_to_key(SCRAMBLE)
        races = self.home / 'solves' / 'ghosts' / f'3x3x3-{ key }.json'
        write_solves(races, {
            'date': 1, 'time': 300_000_000, 'scramble': SCRAMBLE,
            'timer': 'Term-Timer', 'device': 'Fake', 'moves': SOLUTION,
        })
        ghost = {'type': 'ghost', 'reference': key, 'count': 1}
        terminal = self.routine(
            DRILL, SOLVE, DAILY, ghost, TRAIN, DRILL, cubed=True,
        )
        terminal.wait(READY)
        time.sleep(0.1)
        self.cube.turn(SEXY)
        terminal.wait('#001  00:')

        terminal.wait('Step 2/6  SOLVE')
        terminal.wait('Solve #1 ')
        # The drill left the cube where the scramble leads
        terminal.wait('ready to be solved')
        self.cube.turn(UNDO, 20)
        terminal.wait(RESULT)
        terminal.wait('Save & next')
        time.sleep(0.05)
        terminal.press(' ')

        terminal.wait('Step 3/6  DAILY')
        terminal.wait(f'Daily { DAY } attempt #1   scrambling')
        self.solve_on_cube(terminal, daily_scramble(3, DAY))

        terminal.wait('Step 4/6  GHOST')
        terminal.wait('attempt #2   to beat')
        self.solve_on_cube(terminal, SCRAMBLE)

        terminal.wait('Step 5/6  TRAIN')
        terminal.wait(f'#1{ SECOND_NAME }')
        terminal.wait('any key Skip')
        time.sleep(0.1)
        self.cube.turn(self.shown(terminal, 'Scramble '))
        terminal.wait('ready to be solved')
        self.cube.turn(self.shown(terminal, 'Solution '), 60)
        terminal.wait('Save & next')
        time.sleep(0.1)
        terminal.press(' ')

        terminal.wait('Step 6/6  DRILL')
        terminal.wait(READY)
        time.sleep(0.1)
        self.cube.turn(SEXY)
        terminal.wait('Routine complete')
        self.end(terminal)

        # The cube is let go after the last word of the routine
        screen = terminal.text
        self.assertEqual(screen.count('Fake v1 connected'), 1)
        self.assertEqual(screen.count('disconnecting'), 1)
        self.assertEqual(self.flags, [''])
        self.assertEqual(len(self.daily()), 1)
        self.assertEqual(len(json.loads(races.read_text('utf-8'))), 2)
        self.assertEqual(len(self.trained()[CASE]['timings']), 1)


if __name__ == '__main__':
    unittest.main()
