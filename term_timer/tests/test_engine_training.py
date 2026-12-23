"""Tests for the rules of a training."""
import unittest

from cubing_algs.parsing import parse_moves
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.transform.invert import invert_moves
from cubing_algs.vcube import VCube

from term_timer.engine.session import SessionOptions
from term_timer.engine.training import TrainingEngine
from term_timer.engine.training import build_reference_solution
from term_timer.engine.training import step_is_completed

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
            step, parse_moves(setup_of(f'{ before } { solution }')), moves,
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

    def test_no_solution(self) -> None:
        """A step without a solution has no reference."""
        self.assertFalse(build_reference_solution(
            'cross', parse_moves('R U'), parse_moves(''),
        ))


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
