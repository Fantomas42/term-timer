"""Tests for the timer command helpers."""
import asyncio
import unittest
from io import StringIO
from typing import cast
from unittest import mock

from rich.console import Console

from term_timer.arguments import get_parser
from term_timer.client.summary import print_session_doctor
from term_timer.constants import DOCTOR_SESSION_BASELINE_MIN
from term_timer.interface.design.screen import Screen
from term_timer.scripts.commands import timer as timer_module
from term_timer.scripts.commands import trainer as trainer_module
from term_timer.solve import Solve
from term_timer.tests.test_aggregator import analysed_short_solves


def analysable_solves(count: int, *, analysable: bool = True) -> list[Solve]:
    """
    Build a list of solve stand-ins with an analysable flag.

    Args:
        count: Number of solves to build.
        analysable: Value of the analysable attribute on each solve.

    Returns:
        A list of mock solves.

    """
    return [
        cast('Solve', mock.Mock(analysable=analysable))
        for _ in range(count)
    ]


def report_previous(round_size: int, history_size: int) -> object:
    """
    Run print_session_doctor and capture the trend baseline used.

    Args:
        round_size: Connected solves in the round that just ended.
        history_size: Connected solves preceding the round.

    Returns:
        The previous report given to the screen, 'not-called'
        when no report is rendered.

    """
    stack_done = analysable_solves(round_size)
    history = analysable_solves(history_size)

    with mock.patch(
            'term_timer.client.summary.SolvesDoctorAggregator',
    ) as aggregator_cls, mock.patch(
            'term_timer.client.summary.DoctorView',
    ) as view_cls, mock.patch(
            'term_timer.client.summary.SCREEN',
    ):
        aggregator_cls.return_value.results = {
            'total': round_size, 'findings': [],
        }
        print_session_doctor('cfop', stack_done, history)

        if not view_cls.called:
            return 'not-called'
        return view_cls.call_args.kwargs['previous']


class TestPrintSessionDoctor(unittest.TestCase):
    """Baseline selection of the session-end doctor report."""

    def test_no_report_below_three_solves(self) -> None:
        """A round of two connected solves renders nothing."""
        self.assertEqual(report_previous(2, 50), 'not-called')

    def test_baseline_skipped_when_history_too_thin(self) -> None:
        """Fewer than the minimum prior solves disables the trend."""
        previous = report_previous(3, DOCTOR_SESSION_BASELINE_MIN - 1)
        self.assertIsNone(previous)

    def test_baseline_used_at_minimum_history(self) -> None:
        """Exactly the minimum prior solves enables the trend."""
        previous = report_previous(3, DOCTOR_SESSION_BASELINE_MIN)
        self.assertIsNotNone(previous)

    def test_small_round_contrasts_against_stable_floor(self) -> None:
        """A short round still compares against a fuller baseline."""
        previous = report_previous(3, 40)
        self.assertIsNotNone(previous)

    def test_large_round_uses_available_history(self) -> None:
        """A round beyond the floor trends on the history it has."""
        previous = report_previous(20, 15)
        self.assertIsNotNone(previous)

    def test_large_round_skipped_when_history_too_thin(self) -> None:
        """A large round with too few prior solves shows no trend."""
        previous = report_previous(20, DOCTOR_SESSION_BASELINE_MIN - 1)
        self.assertIsNone(previous)

    def test_nothing_diagnosed(self) -> None:
        """An aggregator left without any solve shows no report."""
        with (
                mock.patch(
                    'term_timer.client.summary.SolvesDoctorAggregator',
                ) as aggregator,
                mock.patch('term_timer.client.summary.SCREEN') as screen,
        ):
            aggregator.return_value.results = {'total': 0, 'findings': []}
            print_session_doctor('cfop', analysable_solves(3), [])

        aggregator.assert_called_once()
        self.assertEqual(screen.mock_calls, [])


class TestPrintSessionDoctorOnRealSolves(unittest.TestCase):
    """End-to-end session report over solves already analysed and shown."""

    def test_print_session_doctor_with_real_aggregator(self) -> None:
        """A round of analysed solves reports without blowing up."""
        stack_done = analysed_short_solves()

        output = StringIO()
        with mock.patch(
                'term_timer.client.summary.SCREEN',
                Screen(Console(file=output)),
        ):
            print_session_doctor('cfop', stack_done, [])

        # Parted from the statistics above
        self.assertTrue(output.getvalue().startswith(
            f'\n# doctor, 3x3x3, last { len(stack_done) } solves\n',
        ), output.getvalue())

    def test_bad_replay(self) -> None:
        """A replay that cannot be read ends the command, telling why."""
        output = StringIO()
        for module, command, arguments in (
                (timer_module, timer_module.timer, ['solve']),
                (
                    trainer_module, trainer_module.trainer,
                    ['train', '-s', 'oll'],
                ),
        ):
            options = get_parser().parse_args(arguments)
            options.replay = '/nowhere/replay.json'
            with (
                    self.subTest(arguments[0]),
                    mock.patch.object(
                        module, 'SCREEN', Screen(Console(file=output)),
                    ),
            ):
                self.assertEqual(asyncio.run(command(options)), 1)
                self.assertIn('replay.json', output.getvalue())
            output.truncate(0)

    def test_replay_without_a_solution(self) -> None:
        """A step trained without a solution has no replay."""
        options = get_parser().parse_args(['train', '-s', 'cross'])
        options.replay = 'replay.json'
        self.assertIn(
            'cannot drive the cross',
            trainer_module.incompatible_options(options),
        )
