"""Tests for what is displayed of a training."""
import unittest
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any
from unittest.mock import patch

from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube
from fsrs import State
from rich.text import Text

from term_timer.client.request import complete_options
from term_timer.client.train import TrainScreen
from term_timer.config import CUBE_ORIENTATION
from term_timer.constants import SECOND
from term_timer.constants import TREND_MIN_TIMINGS
from term_timer.fsrs.storage import CaseTraining
from term_timer.fsrs.storage import Trainings
from term_timer.interface.scrambler import Scrambler
from term_timer.interface.training import card_view
from term_timer.interface.training import case_view
from term_timer.interface.training import cases_report
from term_timer.interface.training import due_in
from term_timer.interface.training import executed_moves
from term_timer.interface.training import execution
from term_timer.interface.training import find_case
from term_timer.interface.training import restrict
from term_timer.interface.training import session_view
from term_timer.interface.training import speed_trend
from term_timer.interface.training import summary_view
from term_timer.routine import training_options as step_options
from term_timer.solve import Solve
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


class TestSpeedTrend(unittest.TestCase):
    """The current average against the best one ever."""

    def test_trends(self) -> None:
        """It holds its best level, comes near it, or loses it."""
        peak = [1000] * TREND_MIN_TIMINGS
        for timings, marker in (
                (peak[1:], ('', 'text')),
                (peak, ('↗', 'trend-up')),
                ([*peak, *[1080] * 5], ('↗', 'trend-up')),
                ([*peak, *[1200] * 5], ('→', 'trend-flat')),
                ([*peak, *[1400] * 5], ('↘ +40%', 'trend-down')),
        ):
            with self.subTest(marker, last=timings[-1]):
                stats = Statistics(timings)
                self.assertEqual(
                    speed_trend(stats.speed_trend, stats.peak_ratio), marker,
                )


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


class TestCardView(unittest.TestCase):
    """What is told of a card."""

    def test_dates(self) -> None:
        """The largest unit is told, a day being one of the calendar."""
        now = datetime.now(UTC).astimezone().replace(hour=12, minute=0)
        for delay, told in (
                (timedelta(days=1), ('in 1 day', 'text')),
                (timedelta(days=9), ('in 9 days', 'text')),
                (timedelta(hours=13), ('in 1 day', 'text')),
                (timedelta(hours=3), ('in 3 hours', 'text')),
                (timedelta(minutes=59, seconds=30), ('in 1 hour', 'text')),
                (timedelta(minutes=2), ('in 2 minutes', 'text')),
                (timedelta(seconds=59), ('due now', 'caution')),
                (-timedelta(seconds=59), ('due now', 'caution')),
                (-timedelta(minutes=5), ('overdue 5 minutes', 'caution')),
                (-timedelta(hours=2), ('overdue 2 hours', 'caution')),
                (-timedelta(days=73), ('overdue 73 days', 'bad')),
        ):
            with self.subTest(delay=delay):
                self.assertEqual(due_in(now + delay, now), told)

    def test_states(self) -> None:
        """A card being learnt tells its step, a late one its delay."""
        cards = make_trainings().cases
        for code, state, step in (
                (LEARNING, 'Learning', '1/4'),
                (RELEARNING, 'Relearning', '1/2'),
                (REVIEW, 'Review', ''), (STABLE, 'Stable', ''),
                (CARDLESS, 'New', ''),
        ):
            with self.subTest(state):
                view = card_view(cards[code].fsrs_card)
                self.assertEqual((view.state, view.step), (state, step))
                self.assertEqual(bool(view.due), code != CARDLESS)


class TestSession(unittest.TestCase):
    """What a session trains."""

    def test_selections(self) -> None:
        """How the cases are chosen, and among how many, is told once."""
        asked: dict[str, Any] = {
            'filter': [], 'state': [], 'cases': [],
            'oldest': 0, 'slowest': 0, 'random': 0, 'free_play': False,
        }
        cases: list[tuple[dict[str, Any], bool, list[tuple[str, str]]]] = [
            ({}, True, [
                ('Pool', '3 cases, 57 in all'),
                ('Selection', 'spaced repetition'),
            ]),
            ({}, False, [
                ('Pool', '3 cases, 57 in all'),
                ('Selection', 'all of them'),
            ]),
            ({'filter': ['Dot'], 'state': ['review', 'new']}, True, [
                ('Pool', '3 cases, 9 matching, 57 in all'),
                ('Selection', 'spaced repetition'),
                ('Filter', 'dot'), ('State', 'review & new'),
            ]),
            *(
                ({name: value}, False, [
                    ('Pool', '3 cases, 57 in all'), ('Selection', told),
                ]) for name, value, told in (
                    ('cases', ['27'], 'cases asked for'),
                    ('oldest', 3, 'least practiced'),
                    ('slowest', 3, 'slowest'),
                    ('random', -1, 'random order'),
                    ('random', 3, 'drawn at random'),
                )
            ),
        ]
        for options, scheduled, facts in cases:
            with self.subTest(options=options, scheduled=scheduled):
                view = session_view(
                    'oll', {**asked, **options},
                    {'cases': 3, 'matching': 9, 'total': 57},
                    scheduled=scheduled,
                )
                self.assertEqual((view.label, view.facts), ('CFOP/OLL', facts))

        view = session_view(
            'cross', {**asked, 'free_play': True}, {}, scheduled=False,
        )
        self.assertEqual((view.label, view.free_play), ('CFOP/Cross', True))

    def test_restrict(self) -> None:
        """Only the counts that differ are told."""
        for cases, count, total, told in (
                (3, 3, 3, '3 cases'), (3, 2, 3, '3 cases, 2 matching'),
                (3, 3, 9, '3 cases, 9 in all'),
        ):
            with self.subTest(told):
                self.assertEqual(
                    restrict({'cases': cases, 'total': total}, count), told,
                )


class TestCaseView(unittest.TestCase):
    """How a case stands before an attempt."""

    def test_averages(self) -> None:
        """They are those of the times given, and nothing without them."""
        case = find_case('oll', '27')
        view = case_view(case, {'attempt': 1}, [])
        self.assertEqual((view.best, view.ao5, view.ao12), (None, None, None))
        self.assertEqual(view.solution, '')

        view = case_view(case, {'attempt': 7}, [1000] * 6)
        self.assertEqual(
            (view.attempt, view.best, view.ao5, view.ao12),
            (7, SECOND, SECOND, None),
        )

    def test_solution(self) -> None:
        """Its moves are readable, and lead to a player."""
        view = case_view(
            find_case('oll', '27'), {'attempt': 1}, [], 'z2',
            parse_moves("R U R' U R U2 R'"),
        )
        self.assertEqual(
            Text.from_markup(view.solution).plain, "R U R' U R U2 R'",
        )
        self.assertIn('alg.cubing.net', view.solution_page)


class TestSummary(unittest.TestCase):
    """What a session was worth."""

    def test_cases(self) -> None:
        """A case has its own times, and its card as it is at the end."""
        first, second = find_case('oll', '27'), find_case('oll', '21')
        card = make_card(State.Review, timedelta(days=4))
        view = summary_view(
            'CFOP/OLL',
            [(first, 2 * SECOND), (first, 4 * SECOND), (second, 9 * SECOND)],
            {'27': card}, 1,
        )
        self.assertEqual(
            (view.attempts, view.time, view.mean, view.best, view.worst),
            (3, 15 * SECOND, 5 * SECOND, 2 * SECOND, 9 * SECOND),
        )
        self.assertEqual(
            [
                (case.name, case.attempts, case.mean, case.best)
                for case in view.cases
            ],
            [
                ('OLL 21', 1, 9 * SECOND, 9 * SECOND),
                ('OLL 27', 2, 3 * SECOND, 2 * SECOND),
            ],
        )
        self.assertIsNone(view.cases[0].card)
        self.assertEqual(view.cases[1].card, card_view(card))


class TestTrainScreen(unittest.TestCase):
    """What the screen of a training decides to show."""

    def test_ratings_in_the_help(self) -> None:
        """They are named when they do something."""
        for rated, failed, there in (
                (True, False, True), (True, True, False),
                (False, False, False),
        ):
            with self.subTest(rated=rated, failed=failed):
                screen = make_screen()
                screen.rated, screen.failed = rated, failed
                screen.settle_line(['save', 'discard', 'retry'])
                self.assertEqual('rate' in screen.save_commands[2], there)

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
                with patch.object(Scrambler, 'start_line') as start:
                    screen.start_line(VCube())
                self.assertEqual(bool(start.call_args.args[1].solution), given)

    def test_focus(self) -> None:
        """It is told when it changes only."""
        screen = make_screen()
        data = {
            'case': {'code': '27', 'solution': '', 'attempt': 1},
            'card': None, 'index': 1, 'scramble': 'R', 'oriented': 'R',
            'facelets': VCube().state, 'cube_size': 3,
        }
        told = []
        for name in ('Review', 'Review', 'Learning'):
            screen.read_case(data, [])
            with patch.object(Scrambler, 'start_line') as start:
                screen.scramble_line({
                    **data, 'focus': {'name': name, 'detail': '6 due'},
                })
            told.append(start.call_args.args[1].focus)
        self.assertEqual(told, ['Review · 6 due', '', 'Learning · 6 due'])

    def test_picture(self) -> None:
        """The cube is held as asked, and shows its step."""
        for held, name in (('DF', 'DF'), ('auto', CUBE_ORIENTATION)):
            with self.subTest(held):
                screen = make_screen(orientation=held)
                screen.scramble = parse_moves("R U R' U'")
                cube = VCube()
                cube.rotate(screen.scramble)
                picture = screen.picture(cube)
                self.assertEqual(picture.mode, 'oll')
                self.assertEqual(
                    picture.state.state, cube.oriented_copy(name).state,
                )

    def test_execution(self) -> None:
        """Only what went wrong is told of the moves."""
        clean = Solve(1, SECOND, "R U R'", moves="R@0 U'@400 R'@1000")
        paused = Solve(
            1, 9 * SECOND, "R U R'",
            moves="R@0 R@200 R'@400 y@2000 U'@6000 R'@9000",
        )
        self.assertNotIn('rotation', str(execution(clean)))
        told = str(execution(paused))
        for word in ('missed QTM', 'pause', '1 rotation'):
            self.assertIn(word, told)

    def test_nothing_executed(self) -> None:
        """An attempt made by hand has no moves to tell."""
        self.assertEqual(executed_moves(Solve(1, SECOND, 'R')), [])


if __name__ == '__main__':
    unittest.main()
