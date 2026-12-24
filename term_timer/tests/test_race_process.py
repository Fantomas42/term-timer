"""
Tests for ``daily`` and ``ghost``, with real processes in a terminal.

What a race adds to a solve: a scramble known beforehand, a file of its
own, a time to beat. Whoever is lost, the attempts done are in there.
"""
import json
import os
import signal
import time
import unittest
from datetime import date
from pathlib import Path
from typing import Any
from typing import Final

from cubing_algs.parsing import parse_moves
from cubing_algs.transform.invert import invert_moves

from term_timer.daemon.options import daily_scramble
from term_timer.in_out import scramble_to_key
from term_timer.protocol.discovery import read_address
from term_timer.tests.cube import write_solves
from term_timer.tests.terminal import PseudoTerminal
from term_timer.tests.test_solve_process import CTRL_C
from term_timer.tests.test_solve_process import LOSING_CUBE
from term_timer.tests.test_solve_process import RESULT
from term_timer.tests.test_solve_process import SAVE
from term_timer.tests.test_solve_process import SCRAMBLE
from term_timer.tests.test_solve_process import SOLUTION
from term_timer.tests.test_solve_process import SolveTestCase

DAY: Final = '2026-08-09'


class RaceScenarios(SolveTestCase):
    """What is true of both races."""

    arguments: tuple[str, ...]
    scramble: str
    # What an attempt is called, and the time the first one has to beat
    name: str
    target = ''

    # The time to beat, as soon as there is one
    scrambling = ''

    # Attempts there are before the first one
    former = 0

    @property
    def path(self) -> Path:
        """File of the attempts."""
        raise NotImplementedError

    def solves(self) -> list[dict[str, Any]]:
        """
        Read the attempts written here.

        Returns:
            The attempts, the reference left out.

        """
        if not self.path.exists():
            return []
        solves: list[dict[str, Any]] = json.loads(
            self.path.read_text('utf-8'),
        )

        return solves[self.former:]

    def race(self, *arguments: str, **options: Any) -> PseudoTerminal:  # ruff: ignore[any-type]
        """
        Race in a terminal.

        Returns:
            The terminal.

        """
        return self.open_terminal(*self.arguments, *arguments, **options)

    def replay(self, count: int = 1) -> str:
        """
        Write a replay solving the scramble again and again.

        Returns:
            Its path.

        """
        solution = parse_moves(self.scramble).transform(invert_moves)
        path = self.home / 'replay.json'
        path.write_text(json.dumps({
            'device': {
                'name': 'Fake', 'hardware_version': '1',
                'software_version': '1', 'battery': 80,
            },
            'solves': [{
                'scramble': self.scramble,
                'scramble_moves': ' '.join(
                    f'{ move }@{ index * 5 }'
                    for index, move in enumerate(self.scramble.split())
                ),
                'solution': ' '.join(
                    f'{ move }@{ index * 20 }'
                    for index, move in enumerate(str(solution).split())
                ),
                'finish_moves': SAVE,
                'start_delay': 0.05, 'inspection': 0.05, 'save_delay': 0.05,
            }] * count,
        }), 'utf-8')

        return str(path)

    def case_replay(self) -> None:
        """Race the first attempt with the second one."""
        terminal = self.race('2', '--replay', self.replay(2))
        screen = terminal.wait('Session duration')
        self.end(terminal)
        first = f'{ self.name } attempt #{ self.former + 1 }'
        self.assertRegex(screen, f'{ first } .*{ self.target }')
        second = f'{ self.name } attempt #{ self.former + 2 }'
        self.assertRegex(screen, rf'{ second } .*to beat 00:00\.\d+')
        self.assertRegex(screen, rf'{ second } .*(WIN|LOSS) (by|tie)')
        self.assertRegex(screen, r'Ghost +00:00\.\d+  (WIN|LOSS) ')
        self.assertEqual(len(self.solves()), 2)
        self.assertEqual(
            {solve['scramble'] for solve in self.solves()}, {self.scramble},
        )

    def case_client_killed(self) -> None:
        """Find the attempt with the same command, and decide of it."""
        number = self.former + 1
        first = self.race()
        self.stop(first, number)
        first.kill()
        self.assertEqual(self.flags, [''])

        second = self.race()
        second.wait('Session taken back')
        second.wait(f'{ self.name } attempt #{ number } ')
        second.wait(RESULT)
        second.wait('Save & next')
        time.sleep(0.1)
        second.press('d')
        second.wait(f'{ self.name } attempt #{ number + 1 }   ')
        second.wait('any key Scrambled')
        time.sleep(0.1)
        second.press('q')
        self.end(second)
        self.assertEqual(self.flags, ['DNF'])

    def case_daemon_killed(self) -> None:
        """Go on with the race, the attempt written."""
        number = self.former + 1
        terminal = self.race('2')
        self.stop(terminal, number)
        former = self.address.pid
        os.kill(former, signal.SIGKILL)
        terminal.wait('The last solve is saved')
        self.stop(terminal, number + 1)
        self.assertNotEqual(self.address.pid, former)
        terminal.press('d')
        terminal.wait('Session duration')
        self.end(terminal)
        self.assertEqual(self.flags, ['', 'DNF'])

    def case_daemon_stopped(self) -> None:
        """End the race with its daemon, the attempt kept."""
        terminal = self.race()
        self.stop(terminal, self.former + 1)
        self.command('daemon', 'stop', '--force')
        terminal.wait('The daemon was stopped')
        self.end(terminal, 1)
        self.assertEqual(self.flags, [''])
        self.assertIsNone(read_address(self.home))

    def case_cube_lost(self) -> None:
        """Cancel the attempt under way, not the race."""
        terminal = self.race(
            '1', '--replay', self.replay(4),
            program=('-c', LOSING_CUBE, 'solving'),
        )
        terminal.wait('The attempt is cancelled')
        terminal.wait('Look for the cube')
        self.assertEqual(self.solves(), [])
        time.sleep(0.1)
        terminal.press(' ')
        self.end(terminal)
        self.assertEqual(self.flags, [''])

    def case_interrupted(self) -> None:
        """Keep the attempt on a Ctrl+C in front of its decision."""
        terminal = self.race()
        self.stop(terminal, self.former + 1)
        terminal.press(CTRL_C)
        self.end(terminal)
        self.assertEqual(self.flags, [''])


class TestDaily(RaceScenarios):
    """The scramble of a day."""

    arguments = ('daily', '-d', DAY)
    scramble = daily_scramble(3, DAY)
    name = f'Daily { DAY }'

    test_replay = RaceScenarios.case_replay
    test_client_killed = RaceScenarios.case_client_killed
    test_daemon_killed = RaceScenarios.case_daemon_killed
    test_daemon_stopped = RaceScenarios.case_daemon_stopped
    test_cube_lost = RaceScenarios.case_cube_lost
    test_interrupted = RaceScenarios.case_interrupted

    @property
    def path(self) -> Path:
        """File of the day."""
        return self.home / 'solves' / 'daily' / f'3x3x3-{ DAY }.json'

    def test_two_terminals(self) -> None:
        """Both write in the file of the day."""
        terminals = [self.race('1'), self.race('1')]
        for terminal in terminals:
            self.stop(terminal, 1)
        for terminal in terminals:
            terminal.press(' ')
            self.end(terminal)
        self.assertEqual(self.flags, ['', ''])

    def test_today(self) -> None:
        """Without a date, the day is the one the command is typed on."""
        before = date.today()  # ruff: ignore[call-date-today]
        terminal = self.open_terminal('daily')
        terminal.wait('any key Scrambled')
        terminal.wait('attempt #1   scrambling')
        self.assertTrue(any(
            f'Daily { day } attempt #1 ' in terminal.text
            for day in (before, date.today())  # ruff: ignore[call-date-today]
        ))
        time.sleep(0.1)
        terminal.press('q')
        self.end(terminal)


class TestGhost(RaceScenarios):
    """The scramble of a former solve."""

    arguments = ('ghost', '1')
    scramble = SCRAMBLE
    name = 'Ghost #1'
    target = r'to beat 00:00\.300'
    former = 1

    test_replay = RaceScenarios.case_replay
    test_client_killed = RaceScenarios.case_client_killed
    test_daemon_killed = RaceScenarios.case_daemon_killed
    test_daemon_stopped = RaceScenarios.case_daemon_stopped
    test_cube_lost = RaceScenarios.case_cube_lost
    test_interrupted = RaceScenarios.case_interrupted

    def setUp(self) -> None:
        """Write the solve to race."""
        super().setUp()
        self.reference = {
            'date': 1766883476, 'time': 300_000_000, 'scramble': SCRAMBLE,
            'timer': 'Term-Timer', 'moves': SOLUTION,
        }
        self.session = self.home / 'solves' / '3x3x3.json'
        write_solves(self.session, self.reference)

    def tearDown(self) -> None:
        """Check that a race never touches the other solves."""
        self.assertEqual(
            json.loads(self.session.read_text('utf-8')), [self.reference],
        )
        if self.path.exists():
            self.assertEqual(
                json.loads(self.path.read_text('utf-8'))[0], self.reference,
            )

    @property
    def path(self) -> Path:
        """File of the scramble."""
        return (
            self.home / 'solves' / 'ghosts'
            / f'3x3x3-{ scramble_to_key(SCRAMBLE) }.json'
        )


if __name__ == '__main__':
    unittest.main()
