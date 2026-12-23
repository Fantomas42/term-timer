"""Tests for what is shown of the attempts made on one scramble."""
import unittest
from argparse import Namespace
from typing import TYPE_CHECKING
from unittest import mock

from rich.console import Console as RichConsole
from rich.theme import Theme

from term_timer.arguments import get_parser
from term_timer.client import review as review_mod
from term_timer.client.race import DailyClient
from term_timer.client.race import GhostClient
from term_timer.client.request import race_request
from term_timer.client.review import Subject
from term_timer.client.review import print_scramble_doctor
from term_timer.client.review import print_scramble_review
from term_timer.client.review import race_header
from term_timer.interface.console import theme as console_theme
from term_timer.interface.design.screen import Screen
from term_timer.interface.stats import SolveStatisticsReporter
from term_timer.solve import Solve
from term_timer.tests.test_ghost import make_solve

if TYPE_CHECKING:
    from term_timer.annotations import DoctorReport


class TestRaceHeader(unittest.TestCase):
    """Tests for the header line of a raced session."""

    def test_header_carries_the_time_to_beat(self) -> None:
        """The elected ghost puts its official time in the header."""
        header = race_header(
            '[daily]📅 Daily Scramble - 2026-07-26[/daily]',
            2_608_404_439,
        )

        self.assertIn('Daily Scramble - 2026-07-26', header)
        self.assertIn('2.60', header)

    def test_header_without_ghost_omits_the_time(self) -> None:
        """A ghostless session still announces what it runs."""
        header = race_header('[ghost]Ghost Race - Scramble #3[/ghost]', None)

        self.assertEqual(header, '[ghost]Ghost Race - Scramble #3[/ghost]')


class TestPrintScrambleDoctor(unittest.TestCase):
    """Tests for the diagnostics closing the review of a raced scramble."""

    @staticmethod
    def parse(*args: str) -> Namespace:
        """
        Parse a ghost command line into options.

        Returns:
            The parsed namespace.

        """
        return get_parser().parse_args(['ghost', '1', *args])

    @staticmethod
    def diagnose(
            options: Namespace,
            stack: list[Solve],
    ) -> tuple[str, list[list[Solve]]]:
        """
        Run the report against a stubbed aggregator.

        Returns:
            The rendered output, and the windows the aggregator received.

        """
        recorder = RichConsole(
            record=True, width=120, theme=Theme(console_theme),
        )
        windows: list[list[Solve]] = []

        class AggregatorDouble:
            """An aggregator recording the window it diagnoses."""

            def __init__(self, method_name: str, window: list[Solve]) -> None:
                windows.append(window)
                self.method_name = method_name
                self.results: DoctorReport = {
                    'total': len(window), 'findings': [],
                }

        with (
                mock.patch.object(review_mod, 'SCREEN', Screen(recorder)),
                mock.patch.object(
                    review_mod, 'SolvesDoctorAggregator', AggregatorDouble,
                ),
        ):
            print_scramble_doctor(options, stack)

        return recorder.export_text(), windows

    def test_report_counts_the_attempts(self) -> None:
        """The header names the attempts recorded on the scramble."""
        output, _windows = self.diagnose(
            self.parse(), [make_solve(date=1), make_solve(date=2)],
        )

        self.assertIn('# doctor, 3x3x3, 2 attempts on this scramble', output)

    def test_a_lone_attempt_is_still_diagnosed(self) -> None:
        """A single attempt is worth a report, in the singular."""
        output, _windows = self.diagnose(self.parse(), [make_solve()])

        self.assertIn('# doctor, 3x3x3, 1 attempt on this scramble', output)

    def test_no_trend_markers(self) -> None:
        """A fixed scramble has no preceding window to compare against."""
        output, _windows = self.diagnose(self.parse(), [make_solve()])

        self.assertNotIn('Resolved:', output)

    def test_doctor_disabled_prints_nothing(self) -> None:
        """The analysis toggle silences the review report too."""
        options = self.parse()
        options.show_doctor = False

        output, windows = self.diagnose(options, [make_solve()])

        self.assertEqual(output, '')
        self.assertEqual(windows, [])

    def test_unanalysable_attempts_are_left_out(self) -> None:
        """Only the attempts the doctor can read reach the aggregator."""
        analysable = make_solve(date=1)
        _output, windows = self.diagnose(
            self.parse(),
            [analysable, make_solve(date=2, flag='DNF')],
        )

        self.assertEqual(windows, [[analysable]])

    def test_nothing_analysable_prints_nothing(self) -> None:
        """A scramble raced without a reconstruction reports nothing."""
        output, windows = self.diagnose(
            self.parse(), [make_solve(moves=None)],
        )

        self.assertEqual(output, '')
        self.assertEqual(windows, [])


class TestPrintScrambleReview(unittest.TestCase):
    """Tests for the review of the attempts on a raced scramble."""

    @staticmethod
    def parse(*args: str) -> Namespace:
        """
        Parse a ghost command line into options, doctor left out.

        Returns:
            The parsed namespace.

        """
        options = get_parser().parse_args(['ghost', '1', *args])
        options.show_doctor = False
        return options

    @staticmethod
    def review(options: Namespace) -> list[str]:
        """
        Run the review against a stubbed statistics reporter.

        Returns:
            The reporter methods it called, in order.

        """
        recorder = RichConsole(
            record=True, width=120, theme=Theme(console_theme),
        )
        manager = mock.Mock()

        with (
                mock.patch.object(review_mod, 'SCREEN', Screen(recorder)),
                mock.patch.object(
                    SolveStatisticsReporter, 'print_summary',
                    manager.print_summary,
                ),
                mock.patch.object(
                    SolveStatisticsReporter, 'attempts_listing',
                    manager.attempts_listing,
                ),
                mock.patch.object(
                    SolveStatisticsReporter, 'graph', manager.graph,
                ),
        ):
            print_scramble_review(
                options, [make_solve()], Subject('Round', 'round'),
            )

        return [name for name, _args, _kwargs in manager.mock_calls]

    def test_tendency_graph_closes_the_review(self) -> None:
        """The graph draws the attempts the listing names."""
        options = self.parse()
        options.show_time_graph = True

        self.assertEqual(
            self.review(options),
            ['print_summary', 'attempts_listing', 'graph'],
        )

    def test_time_graph_disabled_drops_the_tendency(self) -> None:
        """The time graph toggle silences the tendency graph too."""
        options = self.parse()
        options.show_time_graph = False

        self.assertEqual(
            self.review(options),
            ['print_summary', 'attempts_listing'],
        )


class TestReviewOfARace(unittest.IsolatedAsyncioTestCase):
    """When leaving a race shows the review of its scramble."""

    async def test_from_two_attempts(self) -> None:
        """A lone attempt has nothing to be compared to."""
        former = {'date': 1, 'time': 10 ** 9, 'scramble': 'R'}
        latter = {**former, 'date': 2}
        for kind, client_class in (
                ('daily', DailyClient), ('ghost', GhostClient),
        ):
            for stored, made, reviewed in (
                    ([], [], []),
                    ([former], [former], []),
                    ([former, latter], [latter], [1, 2]),
                    # In free play, or on a full disk
                    ([former], [latter], [1, 2]),
            ):
                with self.subTest(kind=kind, stored=stored, made=made):
                    options = get_parser().parse_args(
                        [kind, *(['1'] if kind == 'ghost' else [])],
                    )
                    options.free_play = len(stored) < 2
                    client = client_class(options, race_request(options))
                    client.info = {'name': 'x', 'race': {'label': '#1'}}
                    client.solves = [
                        client.build_solve(data, 1) for data in made
                    ]
                    with (
                            mock.patch.object(
                                client, 'read_history',
                                mock.AsyncMock(return_value=stored),
                            ),
                            mock.patch(
                                'term_timer.client.race'
                                '.print_scramble_review',
                            ) as review,
                    ):
                        await client.summarize()
                    self.assertEqual(
                        [
                            solve.date for call in review.call_args_list
                            for solve in call.args[1]
                        ],
                        reviewed,
                    )
                    # What was not written cannot be read again
                    for call in review.call_args_list:
                        self.assertEqual(
                            bool(call.args[2].command), len(stored) == 2,
                        )
