"""
Tests for ``train``, with real processes in a terminal.

What a training adds to a solve: a case chosen for the solver, its card,
and a file of its own. Whoever is lost, the attempts done are in there.
"""
import json
import os
import re
import signal
import time
import unittest
from typing import Any
from typing import Final

from cubing_algs.parsing import parse_moves
from cubing_algs.transform.degrip import degrip_moves

from term_timer.protocol.discovery import read_address
from term_timer.tests.cube import CubeFile
from term_timer.tests.terminal import PseudoTerminal
from term_timer.tests.test_routine_process import DAILY
from term_timer.tests.test_routine_process import RoutineTestCase
from term_timer.tests.test_solve_process import CTRL_C
from term_timer.tests.test_solve_process import SolveTestCase

CASE: Final = '27'

# What only follows the name of an attempt on the frame of its scramble
SECOND_NAME: Final = '  Sune'

TRAIN: Final = {
    'type': 'train', 'step': 'oll', 'cases': [CASE], 'count': 1,
    'show_solution': True, 'show_cube': False,
}


class TrainTestCase(SolveTestCase):
    """The training file of a case, and who fills it."""

    def trained(self, step: str = 'OLL') -> dict[str, Any]:
        """
        Read what was trained.

        Returns:
            The content of the file.

        """
        path = self.home / 'trainings' / 'CFOP' / f'{ step }.json'
        if not path.exists():
            return {}
        content: dict[str, Any] = json.loads(path.read_text('utf-8'))

        return content

    def train(self, *arguments: str, **options: Any) -> PseudoTerminal:  # ruff: ignore[any-type]
        """
        Train a case in a terminal.

        Returns:
            The terminal.

        """
        return self.open_terminal(
            'train', *arguments, '-s', 'oll', '-c', CASE, **options,
        )

    @staticmethod
    def start(terminal: PseudoTerminal, number: int, count: int = 1) -> None:
        """Start an attempt by hand."""
        terminal.wait(f'OLL { CASE } #{ number }{ SECOND_NAME }', count=count)
        terminal.wait('any key Scrambled')
        time.sleep(0.1)
        terminal.press(' ')
        terminal.wait('Go Go Go:')
        time.sleep(0.1)

    def stop(self, terminal: PseudoTerminal, number: int) -> None:
        """Go through an attempt by hand, up to its decision."""
        self.start(terminal, number)
        terminal.press(' ')
        terminal.wait('1-4 Rate')
        time.sleep(0.1)

    def trainer_replay(self, *trainings: dict[str, Any]) -> str:
        """
        Write a replay, its moves being the ones of the case.

        Returns:
            Its path.

        """
        path = self.home / 'replay.json'
        path.write_text(json.dumps({
            'device': {
                'name': 'Fake', 'hardware_version': '1',
                'software_version': '1', 'battery': 80,
            },
            'trainings': [{
                'start_delay': 0.02, 'scramble_pace': 5, 'recognition': 0.05,
                'solve_pace': 60, 'save_delay': 0.05, 'dnf_delay': 0.1,
                'finish_moves': "U@0 U'@50", **training,
            } for training in trainings],
        }), 'utf-8')

        return str(path)

    @staticmethod
    def shown(terminal: PseudoTerminal, title: str) -> str:
        """
        Read moves on the screen.

        Args:
            terminal: The terminal.
            title: The label before them.

        Returns:
            The moves, as the cube senses them.

        """
        # The keys come first
        terminal.wait(title)
        rows = [line.strip('│ ') for line in terminal.lines]
        last = max(
            index for index, row in enumerate(rows) if row.startswith(title)
        )
        moves = rows[last].removeprefix(title)
        for row in rows[last + 1:]:
            # A folded line goes on without a label
            if not re.match(r"[RUFLDBMSExyzrufldb][w2']*( |$)", row):
                break
            moves += f' { row }'
        moves = moves.replace('View ↗', '')

        return ' '.join(
            str(move) for move in degrip_moves(parse_moves(moves))
            if not move.is_rotation_move
        )


class TestTrain(TrainTestCase):
    """From the case to its card."""

    def test_replay(self) -> None:
        """A cube trains alone, every attempt giving a card."""
        terminal = self.train(
            '3', '--replay',
            self.trainer_replay({}, {'outcome': 'dnf'}, {}),
        )
        screen = terminal.wait('Session duration')
        self.end(terminal)
        case = self.trained()[CASE]
        self.assertEqual(len(case['timings']), 2)
        self.assertIn('fsrs', case)
        self.assertIn('Training CFOP/OLL', screen)
        self.assertIn('cases asked for', screen)
        self.assertEqual(screen.count('Executed  '), 2)
        self.assertRegex(screen, r'Rating +Again .*review in 2 minutes')
        self.assertEqual(screen.count(f'OLL { CASE } #3 saved'), 1)
        self.assertEqual(screen.count(f'OLL { CASE } #2 saved as DNF'), 1)
        # A failure leaves no time
        self.assertEqual(len(re.findall(r'Attempt +#2.*', screen)), 2)
        self.assertIn('Training summary CFOP/OLL', screen)

    def test_by_hand(self) -> None:
        """The solver rates, takes back, starts again, and fails."""
        terminal = self.train()
        self.stop(terminal, 1)
        terminal.press('z')
        terminal.wait('OLL 27 #1 discarded')
        self.assertEqual(self.trained(), {})
        self.start(terminal, 1, count=2)
        terminal.press(' ')
        terminal.wait('1-4 Rate')
        time.sleep(0.2)
        terminal.press('r')
        terminal.wait('discarded, the same case comes back')
        self.start(terminal, 1, count=3)
        terminal.press(' ')
        terminal.wait('1-4 Rate')
        time.sleep(0.1)
        terminal.press('4')
        terminal.wait('rated Easy')
        self.start(terminal, 2)
        terminal.press(' ')
        terminal.wait('1-4 Rate')
        time.sleep(0.1)
        terminal.press('q')
        self.end(terminal)
        case = self.trained()[CASE]
        self.assertEqual(len(case['timings']), 2)
        self.assertEqual(case['fsrs']['state'], 2)

    def test_list(self) -> None:
        """The cases are listed, an empty pool being no failure."""
        terminal = self.open_terminal('train', '-s', 'oll', '-l', '-c', CASE)
        terminal.wait('OLL 27')
        self.end(terminal)
        for arguments, code in (((), 1), (('-l',), 0)):
            with self.subTest(arguments):
                terminal = self.open_terminal(
                    'train', '-s', 'oll', '-e', 'stable', *arguments,
                )
                terminal.wait('No case in state "stable" for CFOP/OLL.')
                self.end(terminal, code)


class TestTrainLosses(TrainTestCase):
    """Each process is lost in turn."""

    def test_client_killed(self) -> None:
        """The same command finds the attempt, and rates it."""
        first = self.train()
        self.stop(first, 1)
        first.kill()
        self.assertEqual(len(self.trained()[CASE]['timings']), 1)

        second = self.train()
        second.wait('Session taken back')
        second.wait('1-4 Rate')
        time.sleep(0.1)
        second.press('3')
        second.wait('rated Good')
        second.wait(f'#2{ SECOND_NAME }')
        second.wait('any key Scrambled')
        time.sleep(0.1)
        second.press('q')
        self.end(second)
        case = self.trained()[CASE]
        self.assertEqual(len(case['timings']), 1)
        self.assertIn('fsrs', case)

    def test_daemon_killed(self) -> None:
        """The time is written, and the training goes on."""
        terminal = self.train('2')
        self.stop(terminal, 1)
        os.kill(self.address.pid, signal.SIGKILL)
        terminal.wait('saved as it was')
        self.start(terminal, 1, count=2)
        terminal.press(' ')
        terminal.wait('1-4 Rate')
        time.sleep(0.2)
        terminal.press('3')
        terminal.wait('Session duration')
        self.end(terminal)
        self.assertEqual(len(self.trained()[CASE]['timings']), 2)

    def test_daemon_stopped(self) -> None:
        """The training ends with its daemon, the time kept."""
        terminal = self.train()
        self.stop(terminal, 1)
        self.command('daemon', 'stop', '--force')
        terminal.wait('The daemon was stopped')
        self.end(terminal, 1)
        self.assertEqual(len(self.trained()[CASE]['timings']), 1)
        self.assertIsNone(read_address(self.home))

    def test_cube_lost(self) -> None:
        """The attempt under way is cancelled, not the training."""
        cube = CubeFile(self.home)
        terminal = self.train('1', '-v', '-b', program=cube.program)
        terminal.wait('any key Skip')
        cube.turn(self.shown(terminal, 'Scramble '))
        terminal.wait('ready to be solved')
        cube.turn(self.shown(terminal, 'Solution ').split()[0])
        terminal.wait('Go Go Go:')
        cube.lose()
        terminal.wait('The attempt is cancelled')
        terminal.wait('Look for the cube')
        self.assertEqual(self.trained(), {})
        time.sleep(0.1)
        terminal.press('m')
        self.stop(terminal, 1)
        terminal.press('3')
        self.end(terminal)
        self.assertEqual(len(self.trained()[CASE]['timings']), 1)

    def test_interrupted(self) -> None:
        """A Ctrl+C in front of the decision keeps the time."""
        terminal = self.train()
        self.stop(terminal, 1)
        terminal.press(CTRL_C)
        self.end(terminal)
        self.assertEqual(len(self.trained()[CASE]['timings']), 1)

    def test_two_terminals(self) -> None:
        """Both write in the same file."""
        terminals = [self.train('1'), self.train('1')]
        for terminal in terminals:
            self.stop(terminal, 1)
        for terminal in terminals:
            terminal.press('3')
            self.end(terminal)
        self.assertEqual(len(self.trained()[CASE]['timings']), 2)


class TestTrainInRoutine(TrainTestCase, RoutineTestCase):
    """A training is a step like another one."""

    def test_same_cube(self) -> None:
        """The cube goes on with the next step as the training left it."""
        terminal = self.routine(TRAIN, TRAIN, cubed=True)
        for step in (1, 2):
            terminal.wait(f'Step { step }/2  TRAIN')
            terminal.wait(f'#1{ SECOND_NAME }', count=step)
            terminal.wait('any key Skip')
            time.sleep(0.1)
            self.cube.turn(self.shown(terminal, 'Scramble '))
            terminal.wait('ready to be solved')
            self.cube.turn(self.shown(terminal, 'Solution '), 60)
            terminal.wait('Save & next')
            time.sleep(0.1)
            terminal.press(' ')
        screen = terminal.wait('Routine complete')
        self.end(terminal)
        self.assertEqual(screen.count('Fake v1 connected'), 1)
        self.assertEqual(len(self.trained()[CASE]['timings']), 2)

    def test_refused_step(self) -> None:
        """A case nobody knows ends the routine."""
        terminal = self.routine({**TRAIN, 'cases': ['99']}, DAILY)
        terminal.wait('is unknown')
        self.end(terminal, 1)
        self.assertNotIn('Step 2/2', terminal.text)


if __name__ == '__main__':
    unittest.main()
