"""Tests for what is displayed of a training."""
import unittest
from datetime import timedelta
from typing import Any

from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube
from fsrs import Card
from fsrs import Rating
from fsrs import State
from rich.console import Console as RichConsole

from term_timer.client.request import complete_options
from term_timer.client.train import TrainScreen
from term_timer.constants import SECOND
from term_timer.constants import TREND_MIN_TIMINGS
from term_timer.fsrs.rating import RatingBreakdown
from term_timer.fsrs.scheduler import FSRSScheduler
from term_timer.fsrs.storage import CaseTraining
from term_timer.fsrs.storage import Trainings
from term_timer.interface.training import cases_report
from term_timer.interface.training import find_case
from term_timer.interface.training import speed_trend
from term_timer.routine import training_options as step_options
from term_timer.stats import Statistics
from term_timer.tests.trainings import CARDLESS
from term_timer.tests.trainings import LEARNING
from term_timer.tests.trainings import RELEARNING
from term_timer.tests.trainings import REVIEW
from term_timer.tests.trainings import STABLE
from term_timer.tests.trainings import make_card
from term_timer.tests.trainings import make_trainings


def make_screen(**options: Any) -> TrainScreen:  # ruff: ignore[any-type]
    """
    Prepare the screen of a training.

    Returns:
        The screen.

    """
    line = step_options({'show_cube': False, 'orientation': 'DF'})
    vars(line).update(options)

    return TrainScreen(complete_options(line, 'cfop'))


def trend_of(timings: list[int]) -> str:
    """
    Show how a case goes.

    Returns:
        The marker.

    """
    stats = Statistics(timings)

    return speed_trend(stats.speed_trend, stats.peak_ratio)


class TestSpeedTrend(unittest.TestCase):
    """The current average against the best one ever."""

    def test_trends(self) -> None:
        """It holds its best level, comes near it, or loses it."""
        peak = [1000] * TREND_MIN_TIMINGS
        for timings, marker in (
                (peak[1:], ''),
                (peak, '↗'),
                ([*peak, *[1080] * 5], '↗'),
                ([*peak, *[1200] * 5], '→'),
                ([*peak, *[1400] * 5], '↘ +40%'),
        ):
            with self.subTest(marker, last=timings[-1]):
                self.assertIn(marker, trend_of(timings))
                self.assertEqual(bool(trend_of(timings)), bool(marker))


class TestCasesReport(unittest.TestCase):
    """What ``train --list`` tells of the cases."""

    def test_cases(self) -> None:
        """Every case is there, in the order of the codes."""
        report = cases_report(
            'oll', ['20', STABLE, CARDLESS, LEARNING], make_trainings(),
        )
        self.assertEqual(report.label, 'CFOP/OLL')
        self.assertEqual(
            [
                (row.name, row.attempts, row.state, row.overdue)
                for row in report.cases
            ],
            [
                ('OLL 01', 1, 'Learning', True),
                ('OLL 04', 1, 'Stable', False),
                ('OLL 06', 1, 'New', False),
                ('OLL 20', 0, 'New', False),
            ],
        )
        trained, *_, never = report.cases
        self.assertEqual(trained.second_name, 'Runway')
        self.assertIn('/academy/CFOP/OLL/01/', trained.page)
        self.assertEqual((trained.best, trained.ao5), (2 * SECOND, None))
        self.assertTrue(trained.last)
        self.assertIsNone(never.best)
        self.assertIsNone(never.due)

        self.assertEqual(
            [(row.label, row.cases, row.overdue) for row in report.states],
            [('New', 2, 0), ('Learning', 1, 1), ('Stable', 1, 0)],
        )

    def test_times(self) -> None:
        """An average needs its timings, and can be a DNF."""
        for timings, best, ao5, ao12, trend in (
                ([], None, None, None, ''),
                ([0], 0, None, None, ''),
                ([1000, 0, 0, 0, 0], SECOND, 0, None, ''),
                ([1000] * 12, SECOND, SECOND, SECOND, 'up'),
        ):
            with self.subTest(timings=timings):
                training = CaseTraining(LEARNING, 0, timings)
                row, = cases_report(
                    'oll', [LEARNING],
                    Trainings('CFOP', 'OLL', {LEARNING: training}),
                ).cases
                self.assertEqual(
                    (row.best, row.ao5, row.ao12, row.trend),
                    (best, ao5, ao12, trend),
                )

    def test_step_of_one_case(self) -> None:
        """A step without cards has no state."""
        report = cases_report(
            'cross', [find_case('cross', '').code],
            Trainings(method='CFOP', step='CROSS', cases={}),
        )
        self.assertEqual([row.name for row in report.cases], ['Cross'])
        self.assertFalse(report.states)
        self.assertFalse(report.cases[0].page)


class TestTrainScreen(unittest.TestCase):
    """The lines of an attempt."""

    BREAKDOWN = RatingBreakdown(
        rating=Rating.Good, time_s=2.4, executed_qtm=11, missed_qtm=0,
        pauses=1, tps=4.5, score=0.3, tps_ref=4.0, time_soft=2.0,
        tps_pen=-0.1, pause_pen=0.0, missed_pen=0.0, time_pen=0.4,
        reference_qtm=11,
    )

    @staticmethod
    def shown(screen: TrainScreen, *lines: Any) -> str:  # ruff: ignore[any-type]
        """
        Draw lines.

        Returns:
            What is read.

        """
        assert isinstance(screen.console, RichConsole)  # ruff: ignore[assert]
        with screen.console.capture() as capture:
            for line, args, options in lines:
                line(*args, **options)

        return capture.get().replace('&\n', '& ')

    def test_breakdown(self) -> None:
        """It is only detailed when asked for."""
        for explained in (False, True):
            with self.subTest(explained=explained):
                screen = make_screen(show_breakdown=explained)
                output = self.shown(screen, (screen.fsrs_result_line, (
                    find_case('oll', '27'), Rating.Good, None,
                    FSRSScheduler().update_card(None, Rating.Good),
                    self.BREAKDOWN,
                ), {}))
                self.assertIn('Good', output)
                for label in ('TPS', 'Pauses', 'Missed'):
                    self.assertIs(label in output, explained)

    def test_prompts(self) -> None:
        """Each fits one line: more could not be cleared."""
        screen = make_screen()
        for options, there, missing in (
                ({'dnf': True}, 'DNF', '1-4'),
                ({'manual': True}, 'Rate from 1 to 4', 'Press any key'),
                ({}, '1-4', 'Rate from'),
                ({'rated': False}, 'Press any key', '1-4'),
        ):
            with self.subTest(options):
                output = self.shown(screen, (screen.rating_line, (), {
                    'rated': True, 'manual': False, 'dnf': False, **options,
                }))
                self.assertIn(there, output)
                self.assertNotIn(missing, output)
                self.assertNotIn('\n', output.strip())

    def test_solution(self) -> None:
        """It is given to who asks for it, or learns the case."""
        soon = timedelta(minutes=2)
        for card, asked, given in (
                (None, False, False),
                (None, True, True),
                (make_card(State.Learning, soon), False, True),
                (make_card(State.Relearning, soon), False, True),
                (make_card(State.Review, soon), False, False),
        ):
            with self.subTest(card=card and card.state.name, asked=asked):
                screen = make_screen(show_solution=asked)
                screen.case = find_case('oll', '27')
                screen.card = card
                screen.case_data = {'solution': "R U R'", 'attempt': 3}
                screen.scramble = parse_moves("R U' R'")
                output = self.shown(
                    screen, (screen.start_line, (VCube(),), {}),
                )
                self.assertIs('Solution #' in output, given)
                self.assertIn('OLL 27', output)

    def test_session(self) -> None:
        """What restricts the pool is said once."""
        screen = make_screen()
        asked = {
            'filter': ['Dot'], 'state': ['review', 'new'], 'cases': [],
            'oldest': 0, 'slowest': 0, 'random': 0, 'free_play': False,
        }
        output = self.shown(screen, (screen.trainer_line, (
            asked, {'cases': 3, 'matching': 3, 'total': 57},
        ), {'scheduled': True}))
        for text in ('3 ', 'CFOP/OLL', 'dot filter', 'review & new state'):
            self.assertIn(text, output)

    def test_states(self) -> None:
        """A card says when it is due."""
        screen = make_screen()
        cards = make_trainings().cases
        for code, text in (
                (LEARNING, 'Learning (1/'), (RELEARNING, 'Relearning (1/'),
                (REVIEW, 'overdue'), (STABLE, 'Stable'),
                (CARDLESS, 'New case'),
        ):
            with self.subTest(text):
                card: Card | None = cards[code].fsrs_card
                self.assertIn(text, self.shown(screen, (
                    screen.fsrs_case_line, (find_case('oll', code), card), {},
                )))


if __name__ == '__main__':
    unittest.main()
