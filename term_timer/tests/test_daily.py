"""Tests for the daily scramble command."""
import asyncio
import tempfile
import unittest
from argparse import Namespace
from datetime import date
from pathlib import Path
from unittest.mock import Mock
from unittest.mock import patch

from rich.console import Console as RichConsole

from term_timer.arguments import get_parser
from term_timer.client import review as review_mod
from term_timer.client.consultation import ConsultationError
from term_timer.client.request import parse_date
from term_timer.interface import stats as stats_mod
from term_timer.interface.design.screen import Screen
from term_timer.interface.stats import SolveStatisticsReporter
from term_timer.scripts.commands import daily as daily_mod
from term_timer.solve import Solve
from term_timer.stats import DailySummary
from term_timer.tests.consultation import DirectConsultation
from term_timer.tests.writing import save_solves

SHORT_SCRAMBLE = "L2 D' L' F' L'"
SHORT_MOVES = 'L@0 F@507 L@1019 D@1768 L@2518 L@2608'
DAY = '2026-08-09'


def make_solve(
        date: int = 1766883476,
        time: int = 2608404439,
        *,
        flag: str = '',
) -> Solve:
    """
    Build a Solve fixture on the daily scramble.

    Returns:
        A configured Solve instance.

    """
    solve = Solve(
        date, time, SHORT_SCRAMBLE, moves=SHORT_MOVES, flag=flag,  # type: ignore[arg-type]
    )
    solve.method_name = 'cfop'
    solve.orientation = 'auto'
    return solve


class TestParseDate(unittest.TestCase):
    """Tests for the date argument of the daily command."""

    def test_empty_is_today(self) -> None:
        """An unset date runs the scramble of the day."""
        self.assertEqual(parse_date(''), date.today())  # ruff: ignore[call-date-today]

    def test_explicit_date(self) -> None:
        """A date is read as YYYY-MM-DD."""
        self.assertEqual(parse_date(DAY), date(2026, 8, 9))

    def test_invalid_date(self) -> None:
        """An unparsable date raises."""
        with self.assertRaises(ValueError):
            parse_date('yesterday')


class TestDailyReview(unittest.TestCase):
    """Tests for the review and detail handlers of the daily command."""

    def setUp(self) -> None:
        """Point the daily directory at a temporary folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.solves = Path(tmp.name)
        self.directory = self.solves / 'daily'
        self.directory.mkdir()

    @staticmethod
    def parse(*args: str) -> Namespace:
        """
        Parse a daily command line into options.

        The tendency graph of the review follows the time graph toggle,
        whose default is read from the local display config: it is
        pinned here so the review tests never depend on it.

        Returns:
            The parsed namespace.

        """
        options = get_parser().parse_args(['daily', '-d', DAY, *args])
        options.show_time_graph = True
        return options

    def run_command(self, *args: str) -> tuple[int, str]:
        """
        Run a daily command on the stored day.

        Returns:
            The exit code and the rendered output.

        """
        recorder = RichConsole(
            record=True, width=120,
        )
        options = self.parse(*args)
        with (
                patch.object(review_mod, 'SCREEN', Screen(recorder)),
                patch.object(daily_mod, 'SCREEN', Screen(recorder)),
                patch.object(stats_mod, 'SCREEN', Screen(recorder)),
                patch.object(
                    daily_mod, 'Consultation',
                    DirectConsultation(self.solves),
                ),
        ):
            code = asyncio.run(daily_mod.daily(options))

        return code, recorder.export_text()

    def store_attempts(self) -> None:
        """Store two attempts on the daily scramble."""
        save_solves(
            3,
            DAY,
            [make_solve(), make_solve(date=1766883500, time=1_000_000_000)],
            directory=self.directory,
        )

    def test_review_without_attempts(self) -> None:
        """Reviewing a day with no solve warns."""
        code, output = self.run_command('-r')

        self.assertEqual(code, 1)
        self.assertIn(DAY, output)

    def test_review_lists_the_attempts(self) -> None:
        """The review lists the attempts backing its statistics."""
        self.store_attempts()

        code, output = self.run_command('-r')

        self.assertEqual(code, 0)
        self.assertIn(f'# daily { DAY }, 3x3x3, one scramble', output)
        self.assertIn('# attempts, 3x3x3, 2 attempts', output)

    def test_review_lists_between_summary_and_graph(self) -> None:
        """The listing sits between the statistics and the graph."""
        self.store_attempts()

        manager = Mock()
        with (
                patch.object(
                    SolveStatisticsReporter, 'print_summary',
                    manager.print_summary,
                ),
                patch.object(
                    SolveStatisticsReporter, 'attempts_listing',
                    manager.attempts_listing,
                ),
                patch.object(
                    SolveStatisticsReporter, 'graph', manager.graph,
                ),
        ):
            self.run_command('-r')

        self.assertEqual(
            [name for name, _args, _kwargs in manager.mock_calls],
            ['print_summary', 'attempts_listing', 'graph'],
        )

    def test_detail_shows_a_single_attempt(self) -> None:
        """--detail prints the detail alone, without the review."""
        self.store_attempts()

        code, output = self.run_command('-n', '2')

        self.assertEqual(code, 0)
        self.assertIn('# detail, 3x3x3, #2', output)
        self.assertNotIn('# attempts', output)
        self.assertNotIn('# daily', output)

    def test_detail_of_several_attempts(self) -> None:
        """--detail takes more than one id."""
        self.store_attempts()

        code, output = self.run_command('-n', '1', '2')

        self.assertEqual(code, 0)
        self.assertIn('# detail, 3x3x3, #1', output)
        self.assertIn('# detail, 3x3x3, #2', output)

    def test_detail_of_an_unknown_attempt(self) -> None:
        """An id naming no attempt is reported."""
        self.store_attempts()

        code, output = self.run_command('-n', '9')

        self.assertEqual(code, 1)
        self.assertIn('Invalid solve #9', output)

    def test_detail_keeps_the_valid_ids(self) -> None:
        """An unusable id does not withhold the details that resolve."""
        self.store_attempts()

        code, output = self.run_command('-n', '0', '1')

        self.assertEqual(code, 1)
        self.assertIn('Invalid solve #0', output)
        self.assertIn('# detail, 3x3x3, #1', output)

    def test_detail_without_attempts(self) -> None:
        """Detailing a day with no solve warns."""
        code, _output = self.run_command('-n', '1')

        self.assertEqual(code, 1)

    def test_summary_without_solves(self) -> None:
        """An empty daily library reports nothing recorded."""
        code, output = self.run_command('-l')

        self.assertEqual(code, 1)
        self.assertIn('No daily solved yet', output)

    def test_summary_wins_over_review(self) -> None:
        """--summary is answered before --review."""
        self.store_attempts()

        code, output = self.run_command('-l', '-r', '-n', '1')

        self.assertEqual(code, 0)
        self.assertIn(DAY, output)
        self.assertNotIn('# detail', output)
        self.assertNotIn('# attempts', output)

    def test_summary_is_the_one_of_the_solves(self) -> None:
        """Only the times of the days are needed to sum them up."""
        solves = [
            make_solve(), make_solve(flag='DNF'),
            make_solve(date=1766883500, flag='+2'),
        ]
        for solve in solves:
            solve.session = DAY
        today = date(2026, 8, 12)
        former = DailySummary(3, solves, today)
        told = DailySummary.from_days(3, [
            {'date': day.isoformat(), 'times': times}
            for day, times in former.sessions.items()
        ], today)

        self.assertTrue(former.sessions)
        self.assertEqual(told.sessions, former.sessions)
        self.assertEqual(told.best_day, former.best_day)
        self.assertEqual(told.total_solves, 3)

    def test_no_daemon(self) -> None:
        """A daemon that does not answer is told, and ends the command."""
        with patch.object(
                DirectConsultation, 'ask',
                side_effect=ConsultationError('The daemon is gone'),
        ):
            code, output = self.run_command('-l')

        self.assertEqual(code, 1)
        self.assertIn('The daemon is gone', output)
