"""
Tests for ``routine``, with real processes in a real terminal.

A routine goes from a client of the daemon to a training running by
itself, and back, on one cube connected once.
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
from term_timer.tests.terminal import PseudoTerminal
from term_timer.tests.test_solve_process import CTRL_C
from term_timer.tests.test_solve_process import SCRAMBLE
from term_timer.tests.test_solve_process import SolveTestCase

DAY: Final = '2026-08-09'

SEXY: Final = "R U R' U'"

UNDO: Final = "U R U' R'"

SOLVE: Final = {'type': 'solve', 'scramble': SCRAMBLE, 'count': 1}

DAILY: Final = {'type': 'daily', 'date': DAY, 'count': 1}

DRILL: Final = {'type': 'drill', 'algorithm': SEXY, 'count': 1}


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
        saved = terminal.text.count('Saving  #')
        ready = terminal.text.count('ready to be solved')
        self.cube.turn(scramble)
        terminal.wait('ready to be solved', count=ready + 1)
        self.cube.turn(
            str(parse_moves(scramble).transform(invert_moves)), 20,
        )
        terminal.wait('Saving  #', count=saved + 1)
        time.sleep(0.05)
        terminal.press(' ')


class TestRoutine(RoutineTestCase):
    """From one step to the next."""

    def test_one_cube(self) -> None:
        """Its state goes along, whoever followed it."""
        terminal = self.routine(SOLVE, DRILL, DAILY, SOLVE, cubed=True)
        terminal.wait('Scramble #1:')
        self.solve_on_cube(terminal, SCRAMBLE)

        terminal.wait('Routine 2/4: Drill')
        time.sleep(0.3)
        self.cube.turn(SEXY)

        terminal.wait('Routine 3/4: Daily')
        terminal.wait('Scramble #1:', count=2)
        # The drill left the cube unsolved
        self.cube.turn(UNDO)
        self.solve_on_cube(terminal, daily_scramble(3, DAY))

        terminal.wait('Routine 4/4: Solve')
        terminal.wait('Scramble #1:', count=3)
        self.solve_on_cube(terminal, SCRAMBLE)
        screen = terminal.wait('Routine complete')
        self.end(terminal)

        self.assertEqual(screen.count('initialized successfully'), 1)
        self.assertEqual(screen.count('disconnecting'), 1)
        self.assertEqual(self.flags, ['', ''])
        self.assertEqual(len(self.daily()), 1)
        self.assertEqual(self.daily()[0]['device'], 'Fake')

    def test_quit_goes_on(self) -> None:
        """A step left gives way to the next one."""
        terminal = self.routine(SOLVE, DAILY)
        terminal.wait('Press any key once scrambled')
        time.sleep(0.1)
        terminal.press('q')
        terminal.wait('Routine 2/2: Daily')
        self.stop(terminal, 1)
        terminal.press('q')
        terminal.wait('Routine complete')
        self.end(terminal)
        self.assertEqual(self.solves(), [])
        self.assertEqual(len(self.daily()), 1)

    def test_impossible_step(self) -> None:
        """A step that cannot be run ends the routine, and says why."""
        terminal = self.routine({'type': 'ghost', 'reference': 'abcd'}, SOLVE)
        terminal.wait('Invalid scramble key abcd')
        self.end(terminal, 1)
        self.assertNotIn('2/2', terminal.text)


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
        second.wait('Saving  #1:')
        time.sleep(0.1)
        second.press('d')
        second.wait('Routine 2/2: Daily')
        second.wait('Press any key once scrambled')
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
        terminal.wait('Routine 2/2: Daily')
        terminal.wait('Press any key once scrambled')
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
        self.assertNotIn('2/2', terminal.text)
        self.assertEqual(self.flags, [''])

    def test_cube_lost(self) -> None:
        """The solver goes on by hand, or the routine is over."""
        for key, code in (('m', 0), ('q', 1)):
            with self.subTest(key):
                terminal = self.routine(SOLVE, DAILY, cubed=True)
                terminal.wait('Scramble #1:')
                self.cube.turn(SCRAMBLE)
                terminal.wait('ready to be solved')
                self.cube.lose()
                terminal.wait('to look for the cube')
                time.sleep(0.1)
                terminal.press(key)
                if key == 'm':
                    for step in ('1/2: Solve', '2/2: Daily'):
                        terminal.wait(f'Routine { step }')
                        terminal.wait('Press any key once scrambled')
                        time.sleep(0.1)
                        terminal.press('q')
                    terminal.wait('Routine complete')
                else:
                    terminal.wait('Cube disconnected, ending the session.')
                self.end(terminal, code)

    def test_cube_lost_in_a_drill(self) -> None:
        """A training without its cube ends the routine, as it did."""
        terminal = self.routine(DRILL, DAILY, cubed=True)
        terminal.wait('Routine 1/2: Drill')
        terminal.wait('initialized successfully')
        time.sleep(0.3)
        self.cube.lose()
        terminal.wait('Cube disconnected')
        self.end(terminal, 1)
        self.assertNotIn('2/2', terminal.text)

    def test_interrupted(self) -> None:
        """A Ctrl+C ends the routine, not the step only."""
        terminal = self.routine(SOLVE, DAILY)
        self.stop(terminal, 1)
        terminal.press(CTRL_C)
        self.end(terminal)
        self.assertNotIn('2/2', terminal.text)
        self.assertEqual(self.flags, [''])


if __name__ == '__main__':
    unittest.main()
