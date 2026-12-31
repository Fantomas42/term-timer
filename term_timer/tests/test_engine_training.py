"""Tests for the rules of a training."""
import unittest
from random import Random
from typing import TYPE_CHECKING

from cubing_algs.parsing import parse_moves
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.transform.invert import invert_moves
from cubing_algs.vcube import VCube

from term_timer.constants import SECOND
from term_timer.daemon.cases import open_pool
from term_timer.daemon.options import TrainingOptions
from term_timer.engine.session import SessionOptions
from term_timer.engine.training import AUF_TURNS
from term_timer.engine.training import TrainingEngine
from term_timer.engine.training import build_reference_solution
from term_timer.engine.training import step_is_completed
from term_timer.fsrs.rating import PerformanceRater
from term_timer.fsrs.storage import Trainings
from term_timer.solve import Solve

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation

MS = 1_000_000

SOLUTION = "F R U R' U' F'"


def setup_of(solution: str) -> str:
    """
    Find what a solution solves.

    Args:
        solution: The solution.

    Returns:
        The scramble.

    """
    return str(parse_moves(solution).transform(invert_moves))


def scrambled(scramble: str) -> str:
    """
    Scramble a solved cube.

    Args:
        scramble: The scramble.

    Returns:
        The state it leads to.

    """
    cube = VCube()
    cube.rotate(scramble)

    return cube.state


class TestReferenceSolution(unittest.TestCase):
    """What the cube must perform, the turn of the top layer included."""

    def reference(self, step: str, before: str, solution: str) -> str:
        """
        Build the reference of a case solved after some turn.

        Returns:
            The reference.

        """
        moves = parse_moves(solution)
        found = build_reference_solution(
            step, scrambled(setup_of(f'{ before } { solution }')), 'UF',
            moves,
        )
        # The solution of the case is left as it is
        self.assertEqual(str(moves), solution)

        return str(found)

    def test_turn_before(self) -> None:
        """It comes first, merged in the moves of the same layer."""
        for before, solution, reference in (
                ('', SOLUTION, SOLUTION),
                ('U', SOLUTION, f'U { SOLUTION }'),
                ("U'", SOLUTION, f"U' { SOLUTION }"),
                ('U', f'U { SOLUTION }', f'U2 { SOLUTION }'),
                ("U'", f'U { SOLUTION }', SOLUTION),
                ('U', f'U2 { SOLUTION }', f"U' { SOLUTION }"),
                ('U', f"D { SOLUTION } D'", f"U D { SOLUTION } D'"),
        ):
            with self.subTest(before=before, solution=solution):
                self.assertEqual(
                    self.reference('oll', before, solution), reference,
                )

    @staticmethod
    def solves(scramble: str, before: str, solution: str) -> bool:
        """
        Tell whether a solution solves the cube, but for a last turn.

        Returns:
            True if it does, however the cube is held in the end.

        """
        for after in AUF_TURNS:
            cube = VCube()
            cube.rotate(scramble)
            for moves in (before, solution, after):
                cube.rotate(moves)
            if cube.is_solved:
                return True

        return False

    def test_every_permutation(self) -> None:
        """The turn before is told when needed, one after or not."""
        cases = open_pool(
            TrainingOptions('pll'),
            Trainings(method='CFOP', step='PLL', cases={}),
            Random(4),  # ruff: ignore[suspicious-non-cryptographic-random-usage]
        ).cases
        self.assertEqual(len(cases), 21)

        for case in cases:
            solution = str(case.solution)
            for setup in case.best_setups:
                scramble = str(setup)
                with self.subTest(case=case.case.code, scramble=scramble):
                    found = str(build_reference_solution(
                        'pll', scrambled(scramble), 'UF', case.solution,
                    ))
                    self.assertTrue(self.solves(scramble, '', found))
                    # Never told for nothing
                    self.assertEqual(
                        found == solution,
                        self.solves(scramble, '', solution),
                    )

    def test_turn_after_alone(self) -> None:
        """A turn missing at the end adds none at the beginning."""
        solution = 'M2 U M2 U2 M2 U M2'
        for after in AUF_TURNS:
            with self.subTest(after=after):
                self.assertEqual(str(build_reference_solution(
                    'pll', scrambled(setup_of(f'{ solution } { after }')),
                    'UF', parse_moves(solution),
                )), solution)

    def test_right_execution_is_not_forced(self) -> None:
        """A real attempt, turned before and after as it had to be."""
        scramble = "R U' R F2 U R U R U' R' U' F2 R2"
        moves = "U' L U' U' L' U U L F' L' U' L U L F L' L' U'"
        reference = build_reference_solution(
            'pll', scrambled(scramble), 'UF',
            parse_moves("L U2 L' U2 L F' L' U' L U L F L2"),
        )
        solve = Solve(0, 2 * SECOND, scramble, moves=moves)
        solve.orientation = 'UF'
        rated = PerformanceRater().rate_with_details(solve, 'pll', reference)

        self.assertEqual(rated.executed_qtm, 17)
        self.assertEqual(rated.reference_qtm, 17)
        self.assertFalse(rated.forced)

    def test_no_solution(self) -> None:
        """A step without a solution has no reference."""
        self.assertFalse(build_reference_solution(
            'cross', scrambled('R U'), 'UF', parse_moves(''),
        ))


class TestReferenceFromTheCube(unittest.TestCase):
    """The reference fits the state aimed at, wherever the cube is."""

    @staticmethod
    def references(
            step: str, orientation: 'CubeOrientation', facelets: str,
            *, failing: bool,
    ) -> dict[tuple[str, str], str]:
        """
        Find the reference of every setup of every case of a step.

        Args:
            step: The step trained.
            orientation: How the solver holds the cube.
            facelets: State the cube is in at first.
            failing: Whether another attempt failed just before.

        Returns:
            The references told, by case and setup.

        """
        cases = open_pool(
            TrainingOptions(step),
            Trainings(method='CFOP', step=step.upper(), cases={}),
            Random(4),  # ruff: ignore[suspicious-non-cryptographic-random-usage]
        ).cases

        found = {}
        for case in cases:
            for setup in case.best_setups:
                engine = TrainingEngine(
                    SessionOptions(orientation=orientation), step, rated=True,
                )
                engine.open()
                engine.solution = case.solution
                scramble = engine.unorient(setup)
                engine.prepare(scramble)
                engine.attach('c1', facelets)
                if failing:
                    for clock, move in enumerate(str(scramble).split()):
                        engine.move(move, clock * MS)
                    for clock, move in enumerate(('R', 'U', "F'"), 100):
                        engine.move(move, clock * MS)
                    engine.stop('c1', 200 * MS)
                    engine.kept([], saved=True)
                    engine.settle('save')
                    engine.settled([])
                    engine.prepare(scramble)
                found[case.case.code, str(setup)] = str(engine.reference)

        return found

    def test_after_a_failure(self) -> None:
        """It is the one told from a solved cube, for the same case."""
        for step in ('pll', 'oll', 'f2l'):
            for orientation in ('UF', 'DF'):
                with self.subTest(step=step, orientation=orientation):
                    expected = self.references(
                        step, orientation, SOLVED_FACELETS_3x3x3,
                        failing=False,
                    )
                    found = self.references(
                        step, orientation, SOLVED_FACELETS_3x3x3,
                        failing=True,
                    )
                    self.assertTrue(expected)
                    self.assertEqual({
                        key: (reference, expected[key])
                        for key, reference in found.items()
                        if reference != expected[key]
                    }, {})

    def test_from_a_step_done(self) -> None:
        """A cube left with its OLL done alone changes nothing to it."""
        permuted = parse_moves("R U R' U' R' F R2 U' R' U' R U R' F'")
        for orientation in ('UF', 'DF'):
            engine = TrainingEngine(
                SessionOptions(orientation=orientation), 'oll', rated=True,
            )
            facelets = scrambled(str(engine.unorient(permuted)))
            self.assertTrue(step_is_completed('oll', facelets, orientation))
            expected = self.references(
                'oll', orientation, SOLVED_FACELETS_3x3x3, failing=False,
            )
            for failing in (False, True):
                with self.subTest(orientation=orientation, failing=failing):
                    self.assertEqual(self.references(
                        'oll', orientation, facelets, failing=failing,
                    ), expected)


class TestTrainingEngine(unittest.TestCase):
    """An attempt ends with its step."""

    @staticmethod
    def solving(*, rated: bool = True) -> TrainingEngine:
        """
        Go up to the first move of an attempt.

        Returns:
            The engine.

        """
        engine = TrainingEngine(
            SessionOptions(), 'oll', rated=rated,
        )
        engine.open()
        engine.solution = parse_moves(SOLUTION)
        engine.prepare(parse_moves(setup_of(SOLUTION)))
        engine.attach('c1', SOLVED_FACELETS_3x3x3)
        for clock, move in enumerate(setup_of(SOLUTION).split()):
            engine.move(move, clock * MS)

        return engine

    def test_step_done(self) -> None:
        """The cube is not solved, its OLL is."""
        cube = VCube()
        cube.rotate("R U R' U R U2 R'")
        self.assertFalse(
            step_is_completed('oll', cube.state, 'UF'),
        )
        self.assertTrue(step_is_completed('f2l', cube.state, 'UF'))
        # The last layer is somewhere else for another solver
        self.assertFalse(step_is_completed('f2l', cube.state, 'DF'))

    def test_attempt(self) -> None:
        """It stops at the step, and takes a rating."""
        engine = self.solving()
        for clock, move in enumerate(SOLUTION.split(), 100):
            engine.move(move, clock * MS)
        self.assertEqual(engine.state, 'stop')
        self.assertFalse(engine.failed)
        self.assertEqual(engine.ratings, [1, 2, 3, 4])
        self.assertEqual(engine.verdicts, ['save', 'discard', 'retry'])

    def test_failure(self) -> None:
        """It is Again whatever is said, and nothing when not rated."""
        for rated in (True, False):
            with self.subTest(rated=rated):
                engine = self.solving(rated=rated)
                engine.move('F', 100 * MS)
                engine.stop('c1', 200 * MS)
                self.assertTrue(engine.failed)
                self.assertEqual(engine.ratings, [])
                self.assertIs(engine.deciding, rated)


if __name__ == '__main__':
    unittest.main()
