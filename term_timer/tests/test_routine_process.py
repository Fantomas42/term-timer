"""
Tests for ``routine``, with real processes in a real terminal.

A routine goes from a client of the daemon to the next one, on one cube
connected once.
"""
import json
import os
import signal
import time
import unittest
from typing import Any
from typing import Final

from cubing_algs.parsing import parse_moves
from cubing_algs.transform.invert import invert_moves

from term_timer.daemon.options import daily_scramble
from term_timer.tests.cube import CubeFile
from term_timer.tests.terminal import CURSOR_HIDDEN
from term_timer.tests.terminal import CURSOR_SHOWN
from term_timer.tests.terminal import PseudoTerminal
from term_timer.tests.test_solve_process import CTRL_C
from term_timer.tests.test_solve_process import RESULT
from term_timer.tests.test_solve_process import SCRAMBLE
from term_timer.tests.test_solve_process import SolveTestCase

DAY: Final = '2026-08-09'

SEXY: Final = "R U R' U'"

UNDO: Final = "U R U' R'"

SOLVE: Final = {'type': 'solve', 'scramble': SCRAMBLE, 'count': 1}

DAILY: Final = {'type': 'daily', 'date': DAY, 'count': 1}

DRILL: Final = {
    'type': 'drill', 'algorithm': SEXY, 'count': 1, 'orientation': 'UF',
}


class RoutineTestCase(SolveTestCase):
    """A routine written in its file, and a cube."""

    def setUp(self) -> None:
        """Prepare a cube."""
        super().setUp()
        self.cube = CubeFile(self.home)

    def routine(
            self, *sessions: dict[str, Any], cubed: bool = False,
    ) -> PseudoTerminal:
        """
        Run a routine in a terminal.

        Returns:
            The terminal.

        """
        path = self.home / 'steps.json'
        path.write_text(json.dumps({'sessions': sessions}), 'utf-8')

        if not cubed:
            return self.open_terminal('routine', str(path))

        return self.open_terminal(
            'routine', str(path), '-b', program=self.cube.program,
        )

    def assert_held_once(self, terminal: PseudoTerminal) -> None:
        """Check that the terminal was taken once, and given back once."""
        for code in (CURSOR_HIDDEN, CURSOR_SHOWN):
            self.assertEqual(terminal.output.count(code), 1)

    def daily(self) -> list[dict[str, Any]]:
        """
        Read the attempts of the day.

        Returns:
            The attempts.

        """
        path = self.home / 'solves' / 'daily' / f'3x3x3-{ DAY }.json'
        if not path.exists():
            return []
        solves: list[dict[str, Any]] = json.loads(path.read_text('utf-8'))

        return solves

    def solve_on_cube(self, terminal: PseudoTerminal, scramble: str) -> None:
        """Scramble the cube, solve it, and save."""
        self.cube.turn(scramble)
        terminal.wait('ready to be solved')
        self.cube.turn(
            str(parse_moves(scramble).transform(invert_moves)), 20,
        )
        terminal.wait('Save & next')
        time.sleep(0.05)
        terminal.press(' ')


class TestRoutine(RoutineTestCase):
    """From one step to the next."""

    def test_one_cube(self) -> None:
        """Its state goes along, whoever followed it."""
        terminal = self.routine(SOLVE, DRILL, DAILY, SOLVE, cubed=True)
        terminal.wait('Solve #1   scrambling')
        self.solve_on_cube(terminal, SCRAMBLE)

        terminal.wait('Step 2/4  DRILL')
        time.sleep(0.3)
        self.cube.turn(SEXY)

        terminal.wait('Step 3/4  DAILY')
        terminal.wait(f'Daily { DAY } attempt #1   scrambling')
        # The drill left the cube unsolved
        self.cube.turn(UNDO)
        self.solve_on_cube(terminal, daily_scramble(3, DAY))

        terminal.wait('Step 4/4  SOLVE')
        terminal.wait('Solve #1   scrambling')
        self.solve_on_cube(terminal, SCRAMBLE)
        terminal.wait('Routine complete')
        self.end(terminal)

        # The cube is let go after the last word of the routine
        screen = terminal.text
        self.assertEqual(screen.count('Fake v1 connected'), 1)
        self.assertEqual(screen.count('disconnecting'), 1)
        self.assertIn(f'DRILL  { SEXY }, 1 time', screen)
        self.assert_held_once(terminal)
        self.assertEqual(self.flags, ['', ''])
        self.assertEqual(len(self.daily()), 1)
        self.assertEqual(self.daily()[0]['device'], 'Fake')

    def test_bar(self) -> None:
        """It is the one of the step under way, whose cube stays."""
        terminal = self.routine(SOLVE, DAILY, cubed=True)
        terminal.wait('Solve #1   scrambling')
        first = terminal.lines[-1]
        self.assertIn('SOLVE  · Routine 1/2 · default', first)
        self.assertIn('● Fake', first)
        self.solve_on_cube(terminal, SCRAMBLE)
        terminal.wait(f'Daily { DAY } attempt #1   scrambling')
        second = terminal.lines[-1]
        self.assertIn(f'DAILY  · Routine 2/2 · { DAY }', second)
        self.assertIn('● Fake', second)
        # No step was drawn with a bar without the cube, but the search
        connected = terminal.output.index('connected')
        self.assertNotIn('keyboard', terminal.output[connected:])
        time.sleep(0.1)
        terminal.press('q')
        self.end(terminal)

    def test_single_step(self) -> None:
        """A routine of one step is one all the same."""
        terminal = self.routine(SOLVE)
        terminal.wait('Step 1/1  SOLVE  default, 1 time')
        self.stop(terminal, 1)
        terminal.press(' ')
        terminal.wait('Routine complete! 1 step')
        self.end(terminal)
        self.assert_held_once(terminal)
        self.assertEqual(self.flags, [''])

    def test_unknown_step(self) -> None:
        """It ends the routine when its turn comes, the terminal back."""
        terminal = self.routine(SOLVE, {'type': 'nap'}, SOLVE)
        terminal.wait('any key Scrambled')
        time.sleep(0.1)
        terminal.press('q')
        terminal.wait('Step 2/3  NAP')
        terminal.wait('Unknown session type: nap')
        self.end(terminal, 1)
        self.assert_held_once(terminal)
        self.assertNotIn('Routine complete', terminal.text)

    def test_quit_goes_on(self) -> None:
        """A step left gives way to the next one."""
        terminal = self.routine(SOLVE, DAILY)
        terminal.wait('any key Scrambled')
        time.sleep(0.1)
        terminal.press('q')
        terminal.wait('Step 2/2  DAILY')
        self.stop(terminal, 1)
        terminal.press('q')
        terminal.wait('Routine complete')
        self.end(terminal)
        self.assert_held_once(terminal)
        self.assertEqual(self.solves(), [])
        self.assertEqual(len(self.daily()), 1)

    def test_impossible_step(self) -> None:
        """A step that cannot be run ends the routine, and says why."""
        terminal = self.routine({'type': 'ghost', 'reference': 'abcd'}, SOLVE)
        terminal.wait('Invalid scramble key abcd')
        self.end(terminal, 1)
        self.assertNotIn('Step 2/2', terminal.text)


class TestLosses(RoutineTestCase):
    """Each process is lost in turn."""

    def test_client_killed(self) -> None:
        """The solve is written, and the same routine decides of it."""
        first = self.routine(SOLVE, DAILY)
        self.stop(first, 1)
        first.kill()
        self.assertEqual(self.flags, [''])

        second = self.routine(SOLVE, DAILY)
        second.wait('Session taken back')
        second.wait(RESULT)
        second.wait('Save & next')
        time.sleep(0.1)
        second.press('d')
        second.wait('Step 2/2  DAILY')
        second.wait('any key Scrambled')
        time.sleep(0.1)
        second.press('q')
        self.end(second)
        self.assertEqual(self.flags, ['DNF'])

    def test_daemon_killed(self) -> None:
        """The step ends with what is saved, the next one goes on."""
        terminal = self.routine(SOLVE, DAILY)
        self.stop(terminal, 1)
        os.kill(self.address.pid, signal.SIGKILL)
        terminal.wait('The last solve is saved')
        terminal.wait('Step 2/2  DAILY')
        terminal.wait('any key Scrambled')
        time.sleep(0.1)
        terminal.press('q')
        terminal.wait('Routine complete')
        self.end(terminal)
        self.assertEqual(self.flags, [''])

    def test_daemon_stopped(self) -> None:
        """A daemon stopped on purpose ends the routine."""
        terminal = self.routine(SOLVE, DAILY)
        self.stop(terminal, 1)
        self.command('daemon', 'stop', '--force')
        terminal.wait('The daemon was stopped')
        self.end(terminal, 1)
        self.assertNotIn('Step 2/2', terminal.text)
        self.assertEqual(self.flags, [''])

    def test_cube_lost(self) -> None:
        """The solver goes on by hand, or the routine is over."""
        for key, code in (('m', 0), ('q', 1)):
            with self.subTest(key):
                terminal = self.routine(SOLVE, DAILY, cubed=True)
                terminal.wait('Solve #1   scrambling')
                self.cube.turn(SCRAMBLE)
                terminal.wait('ready to be solved')
                self.cube.lose()
                terminal.wait('Look for the cube')
                time.sleep(0.1)
                terminal.press(key)
                if key == 'm':
                    for step in ('1/2  SOLVE', '2/2  DAILY'):
                        terminal.wait(f'Step { step }')
                        terminal.wait('any key Scrambled')
                        time.sleep(0.1)
                        terminal.press('q')
                    terminal.wait('Routine complete')
                else:
                    terminal.wait('The cube is gone, the routine ends')
                self.end(terminal, code)

    def test_cube_lost_before_the_next_step(self) -> None:
        """The solve is kept, and the routine does not go on by hand."""
        terminal = self.routine(SOLVE, DAILY, cubed=True)
        terminal.wait('Solve #1   scrambling')
        self.cube.turn(SCRAMBLE)
        terminal.wait('ready to be solved')
        self.cube.turn(UNDO, 20)
        terminal.wait('Save & next')
        self.cube.lose()
        terminal.wait('The cube is gone.')
        time.sleep(0.1)
        terminal.press(' ')
        terminal.wait('The cube is gone, the routine ends')
        self.end(terminal, 1)
        self.assert_held_once(terminal)
        self.assertNotIn('Step 2/2', terminal.text)
        self.assertEqual(self.flags, [''])

    def test_terminated(self) -> None:
        """A signal ends it, and tells which one."""
        terminal = self.routine(SOLVE, DAILY)
        self.stop(terminal, 1)
        terminal.process.send_signal(signal.SIGTERM)
        self.end(terminal, 128 + signal.SIGTERM)
        self.assertNotIn('Step 2/2', terminal.text)
        self.assertEqual(self.flags, [''])

    def test_interrupted(self) -> None:
        """A Ctrl+C ends the routine, not the step only."""
        terminal = self.routine(SOLVE, DAILY)
        self.stop(terminal, 1)
        terminal.press(CTRL_C)
        self.end(terminal)
        self.assertNotIn('Step 2/2', terminal.text)
        self.assertEqual(self.flags, [''])


if __name__ == '__main__':
    unittest.main()
