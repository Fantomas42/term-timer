"""Tests for the rules of a race."""
import unittest
from typing import TYPE_CHECKING
from typing import cast

from cubing_algs.vcube import VCube

from term_timer.engine.events import RecordedMove
from term_timer.engine.race import elect_ghost
from term_timer.engine.race import join_reference
from term_timer.engine.steps import GhostSplits
from term_timer.engine.steps import StepTracker
from term_timer.tests.test_ghost import make_solve

if TYPE_CHECKING:
    from term_timer.solve import SolveData

SECOND = 1_000_000_000


def attempt(date: int, time: int = SECOND, flag: str = '') -> 'SolveData':
    """
    Make an attempt up.

    Returns:
        The attempt, as it is stored.

    """
    return make_solve(date, time, flag=flag).as_save


class TestElectGhost(unittest.TestCase):
    """The attempt to beat."""

    def test_fastest_with_its_penalty(self) -> None:
        """A +2 costs its two seconds, a DNF never races."""
        clean = make_solve(1, 3 * SECOND)
        penalised = make_solve(2, 2 * SECOND, flag='+2')
        failed = make_solve(3, SECOND, flag='DNF')
        manual = make_solve(4, 2 * SECOND, moves=None)

        self.assertIsNone(elect_ghost([]))
        self.assertIsNone(elect_ghost([failed]))
        self.assertIs(elect_ghost([penalised, failed]), penalised)
        self.assertIs(elect_ghost([penalised, clean, failed]), clean)
        self.assertIs(elect_ghost([clean, manual]), manual)

    def test_tie(self) -> None:
        """The oldest one keeps its place."""
        first = make_solve(1)

        self.assertIs(elect_ghost([first, make_solve(2)]), first)


class TestJoinReference(unittest.TestCase):
    """The reference is one of the attempts, and costs none of them."""

    def test_joined(self) -> None:
        """It takes its place by date, once, as it is given."""
        reference = attempt(2, flag='+2')

        for history, dates in (
                ([], [2]),
                ([attempt(3)], [2, 3]),
                ([attempt(1), attempt(3)], [1, 2, 3]),
                ([attempt(2), attempt(3)], [2, 3]),
        ):
            with self.subTest(dates=dates):
                joined = join_reference(history, reference)

                self.assertEqual([data['date'] for data in joined], dates)
                self.assertIn(reference, joined)

    def test_attempts_of_the_same_second(self) -> None:
        """Two attempts sharing a date are two attempts."""
        history = [attempt(5, 1), attempt(5, 2)]

        self.assertEqual(
            join_reference(history, attempt(2)), [attempt(2), *history],
        )


class TestSplits(unittest.TestCase):
    """The times of the ghost, step after step."""

    @staticmethod
    def follow(splits: GhostSplits) -> list[int | None]:
        """
        Do every step but the cross with one move.

        Returns:
            What the ghost had at each of them.

        """
        tracker = StepTracker('cf4op', 'DF', splits)
        cube = VCube(size=3)
        cube.rotate('F')
        tracker.follow(cube.state, [RecordedMove('F', 0)], 0)
        cube.rotate("F'")

        return [
            cast('int | None', step['ghost']) for step in tracker.follow(
                cube.state,
                [RecordedMove('F', 0), RecordedMove("F'", SECOND)],
                SECOND,
            )
        ]

    def test_by_position(self) -> None:
        """The n-th pair races the n-th pair."""
        self.assertEqual(
            self.follow(((1,), (2, 3, 4, 5), (6,), (7,))),
            [1, 2, 3, 4, 5, 6, 7],
        )

    def test_missing(self) -> None:
        """A step the ghost does not have is raced by nothing."""
        self.assertEqual(self.follow(()), [None] * 7)
        self.assertEqual(
            self.follow(((), (2, 3), (6,))),
            [None, 2, 3, None, None, 6, None],
        )


if __name__ == '__main__':
    unittest.main()
