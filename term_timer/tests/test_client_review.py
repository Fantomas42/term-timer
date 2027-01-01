"""Tests for what is shown of the attempts made on one scramble."""
import re
import unittest
from argparse import Namespace
from typing import TYPE_CHECKING
from unittest import mock

from rich.console import Console as RichConsole

from term_timer.arguments import get_parser
from term_timer.client import review as review_mod
from term_timer.client.race import DailyClient
from term_timer.client.race import GhostClient
from term_timer.client.race import RaceClient
from term_timer.client.request import race_request
from term_timer.client.review import Subject
from term_timer.client.review import print_scramble_doctor
from term_timer.client.review import print_scramble_review
from term_timer.exceptions import ReplayError
from term_timer.interface.design.screen import Screen
from term_timer.interface.stats import SolveStatisticsReporter
from term_timer.solve import Solve
from term_timer.tests.test_ghost import make_solve

if TYPE_CHECKING:
    from term_timer.annotations import DoctorReport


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
            record=True, width=120,
        )
        windows: list[list[Solve]] = []

        class AggregatorDouble:
            """An aggregator recording the window it diagnoses."""

            def __init__(self, method_name: str, window: list[Solve]) -> None:
                windows.append(window)
                self.method_name = method_name
                self.results: DoctorReport = {
                    'total': len(window), 'findings': [],
                    'pairs': [],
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

    def test_nothing_diagnosed(self) -> None:
        """An aggregator left without any solve shows no report."""
        with (
                mock.patch.object(review_mod, 'SCREEN') as screen,
                mock.patch.object(
                    review_mod, 'SolvesDoctorAggregator',
                ) as aggregator,
        ):
            aggregator.return_value.results = {'total': 0, 'findings': []}
            print_scramble_doctor(self.parse(), [make_solve()])

        aggregator.assert_called_once()
        self.assertEqual(screen.mock_calls, [])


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
            record=True, width=120,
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


class TestRace(unittest.IsolatedAsyncioTestCase):
    """What a race adds to a session: its name and the time to beat."""

    @staticmethod
    def build(kind: str, *arguments: str) -> DailyClient | GhostClient:
        """
        Build the client of a race that is open.

        Returns:
            The client.

        """
        options = get_parser().parse_args([kind, *arguments])
        client = (DailyClient if kind == 'daily' else GhostClient)(
            options, race_request(options),
        )
        client.info = {
            'name': '2026-12-31' if kind == 'daily' else '79ea140539ce9a4d',
            'race': {'label': '#500', 'scramble': 'R U', 'time': None},
        }

        return client

    async def test_name(self) -> None:
        """The day is the one of the opening, whatever the day it is."""
        for kind, arguments, name, title in (
                ('daily', (), 'Daily 2026-12-31', '2026-12-31'),
                ('ghost', ('500',), 'Ghost #500', '#500'),
        ):
            client = self.build(kind, *arguments)
            with mock.patch.object(client, 'read_info'):
                self.assertTrue(client.announce())
            client.screen.counter = 2
            self.assertEqual(client.screen.attempt, f'{ name } attempt #2')
            client.tell_session()
            self.assertEqual(client.footer.state.name, title)
            self.assertEqual(client.footer.state.count, '#2')

    async def test_target(self) -> None:
        """The time to beat is the one told before the scramble."""
        client = self.build('daily')
        await client.on_scramble({})
        self.assertIsNone(client.screen.target)
        race = {**client.info['race'], 'time': 10 ** 10}
        await client.on_info({**client.info, 'race': race})
        self.assertIsNone(client.screen.target)
        await client.on_scramble({})
        self.assertEqual(client.screen.target, 10 ** 10)

    async def test_penalty(self) -> None:
        """Two seconds more lose a race, a DNF needing no word."""
        client = self.build('daily')
        for flag, target, changed, wanted in (
                ('+2', 10 ** 10, True, '[bad]LOSS +1.00[/bad]'),
                ('+2', 11 * 10 ** 9, True, '[good]WIN 0.00[/good]'),
                ('', 10 ** 10, True, '[good]WIN -1.00[/good]'),
                ('', 10 ** 10, False, ''), ('+2', None, True, ''),
                ('DNF', 10 ** 10, True, ''),
        ):
            with self.subTest(flag=flag, target=target, changed=changed):
                solve = client.build_solve({
                    'date': 1, 'time': 9 * 10 ** 9, 'scramble': 'R U',
                    'flag': flag,
                }, 2)
                client.screen.target = target
                message, _kind = client.verdict(solve, changed=changed)
                self.assertEqual(
                    ''.join(re.findall(r'\[(?:good|bad)\].*', message)), wanted,
                )

    async def test_replay_of_another_scramble(self) -> None:
        """A replay that does not fit the race ends the command."""
        client = self.build('daily')
        with (
                mock.patch.object(client, 'read_info'),
                mock.patch(
                    'term_timer.client.race.load_scramble_replay',
                    side_effect=ReplayError('Another scramble'),
                ),
                mock.patch.object(client.screen, 'say') as say,
        ):
            self.assertFalse(client.announce())
        say.assert_called_once_with('Another scramble', 'bad')
        self.assertEqual(client.code, 1)

    async def test_nothing_known(self) -> None:
        """A race left before it is known has no review."""
        client = self.build('daily')
        client.info = {}
        with mock.patch.object(client, 'read_history') as read:
            await client.summarize()
        read.assert_not_called()

    async def test_subject(self) -> None:
        """Each race says what it is about."""
        options = get_parser().parse_args(['daily'])
        client = RaceClient(options, race_request(options))
        with self.assertRaises(NotImplementedError):
            client.subject  # ruff: ignore[useless-expression]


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
