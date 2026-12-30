"""Tests for the cases a training goes through."""
import unittest
from datetime import timedelta
from random import Random
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from cubing_algs.parsing import parse_moves
from fsrs import State

from term_timer.daemon.cases import CasePool
from term_timer.daemon.cases import open_pool
from term_timer.daemon.options import TrainingOptions
from term_timer.fsrs.storage import CaseTraining
from term_timer.fsrs.storage import Trainings
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import ProtocolError
from term_timer.tests.trainings import CARDLESS
from term_timer.tests.trainings import LEARNING
from term_timer.tests.trainings import RELEARNING
from term_timer.tests.trainings import REVIEW
from term_timer.tests.trainings import SQUARE
from term_timer.tests.trainings import STABLE
from term_timer.tests.trainings import make_card
from term_timer.tests.trainings import make_trainings


class TestCasePool(unittest.TestCase):
    """What the options leave of a step."""

    def setUp(self) -> None:
        """Prepare the trainings."""
        self.trainings = make_trainings()

    def pool(self, step: str = 'oll', **options: Any) -> CasePool:  # ruff: ignore[any-type]
        """
        Choose the cases.

        Returns:
            The pool.

        """
        return open_pool(
            TrainingOptions(step, **options), self.trainings,
            Random(4),  # ruff: ignore[suspicious-non-cryptographic-random-usage]
        )

    def codes(self, step: str = 'oll', **options: Any) -> set[str]:  # ruff: ignore[any-type]
        """
        Choose the cases.

        Returns:
            Their codes.

        """
        return {
            chosen.case.code for chosen in self.pool(step, **options).cases
        }

    def test_states(self) -> None:
        """A state is the one shown: a card due later is stable."""
        for states, codes in (
                (('learning',), {LEARNING, SQUARE}),
                (('relearning',), {RELEARNING}),
                (('review',), {REVIEW}),
                (('Stable',), {STABLE}),
                (('review', 'stable'), {REVIEW, STABLE}),
        ):
            with self.subTest(states):
                self.assertEqual(self.codes(states=states), codes)

        new = self.codes(states=('new',))
        self.assertIn(CARDLESS, new)
        self.assertEqual(len(new), 52)

    def test_restrictions_combined(self) -> None:
        """Families, states and selections restrict one another."""
        learning = ('learning',)
        for options, codes in (
                ({'states': learning, 'filters': ('Square',)}, {SQUARE}),
                (
                    {'states': learning, 'cases': (LEARNING, REVIEW)},
                    {LEARNING},
                ),
                ({'states': ('review',), 'oldest': 5}, {REVIEW}),
        ):
            with self.subTest(options):
                self.assertEqual(self.codes(**options), codes)

    def test_filters(self) -> None:
        """A family or a group, whatever its case, one or the other."""
        dot = self.codes(filters=('dot',))
        self.assertIn(LEARNING, dot)
        self.assertNotIn(SQUARE, dot)
        self.assertEqual(self.codes(filters=('DOT',)), dot)
        self.assertEqual(
            self.codes(filters=('dot', 'square')),
            dot | self.codes(filters=('square',)),
        )
        self.assertEqual(len(self.codes(filters=('OCLL',))), 7)

    def test_selections(self) -> None:
        """The ones to train the most are chosen."""
        self.trainings.cases = {
            f'{ rank:02d}': CaseTraining(
                code=f'{ rank:02d}', last_date=100 - rank,
                timings=[1000 + rank] * 12,
            )
            for rank in range(1, 58)
        }
        self.assertEqual(self.codes(oldest=2), {'57', '56'})
        self.assertEqual(self.codes(slowest=2), {'57', '56'})
        self.assertEqual(len(self.codes(random=3)), 3)
        self.assertEqual(len(self.codes(random=-1)), 57)

        del self.trainings.cases['10']
        self.trainings.cases['11'].timings = [500]
        self.assertEqual(self.codes(oldest=1), {'10'})
        self.assertEqual(self.codes(slowest=2), {'10', '11'})

    def test_counts(self) -> None:
        """What matches is counted before the selection."""
        self.assertEqual(
            self.pool(filters=('OCLL',), oldest=2).as_info,
            {'cases': 2, 'matching': 7, 'total': 57},
        )

    def test_refused(self) -> None:
        """An empty pool and an unknown case are not the same failure."""
        refusals: tuple[tuple[dict[str, Any], ErrorCode, str], ...] = (
                (
                    {'filters': ('Nope',)}, ErrorCode.NOT_FOUND,
                    'No case matching filter "nope" for CFOP/OLL.',
                ),
                (
                    {'states': ('stable',), 'filters': ('Square',)},
                    ErrorCode.NOT_FOUND, 'No case in state "stable"',
                ),
                (
                    {'cases': ('99',), 'states': ('stable',)},
                    ErrorCode.NOT_ALLOWED, 'is unknown',
                ),
        )
        for options, code, message in refusals:
            with (
                    self.subTest(options),
                    self.assertRaises(ProtocolError) as caught,
            ):
                self.pool(**options)
            self.assertEqual(caught.exception.code, code)
            self.assertIn(message, str(caught.exception))

    def test_pool_drained(self) -> None:
        """A case leaving the wanted states never comes back."""
        pool = self.pool(states=('learning',))
        cases = self.trainings.cases
        cases[SQUARE].fsrs_card = make_card(State.Review, timedelta(days=2))
        cases[REVIEW].fsrs_card = make_card(State.Learning, timedelta())
        self.assertTrue(pool.refresh_state_pool())
        self.assertEqual(set(pool.probabilities), {LEARNING})

        cases[SQUARE].fsrs_card = make_card(State.Learning, timedelta())
        cases[LEARNING].fsrs_card = None
        self.assertFalse(pool.refresh_state_pool())

    def test_pool_without_states(self) -> None:
        """Nothing leaves a pool chosen another way."""
        pool = self.pool(cases=(LEARNING,))
        self.trainings.cases[LEARNING].fsrs_card = None
        self.assertTrue(pool.refresh_state_pool())

    def test_solutions(self) -> None:
        """The solution of the solver is taken before the usual one."""
        def solution(code: str) -> str:
            return str(self.pool(cases=(code,)).cases[0].solution)

        usual = solution(LEARNING)
        self.assertTrue(usual)
        self.trainings.cases[LEARNING].solution = "R U R' U'"
        self.assertEqual(solution(LEARNING), "R U R' U'")

    def test_steps_of_one_case(self) -> None:
        """A cross has neither cases to choose nor a solution."""
        self.trainings = Trainings(method='CFOP', step='CROSS', cases={})
        cases = self.pool('cross').cases
        self.assertEqual(len(cases), 1)
        self.assertFalse(cases[0].solution)

    def test_no_setup(self) -> None:
        """A case led to by turning the cube only cannot be trained."""
        case = SimpleNamespace(
            code='X', setup_algorithms=[parse_moves('x R')],
        )
        with (
                patch(
                    'term_timer.daemon.cases.get_collection',
                    return_value=SimpleNamespace(cases={'X': case}),
                ),
                self.assertRaises(ProtocolError) as caught,
        ):
            self.pool()
        self.assertIn('No available setup', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
