"""Tests for the analysis of a solve sent and learnt again."""
import io
import json
import unittest
from unittest.mock import patch

from rich.console import Console as RichConsole
from rich.theme import Theme

from term_timer.analysis import learn_analysis
from term_timer.analysis import spell_analysis
from term_timer.interface.console import theme as console_theme
from term_timer.interface.stats import StatisticsPrinter
from term_timer.methods.base import Analyser
from term_timer.solve import Solve
from term_timer.tests import test_solve_32
from term_timer.tests import test_solve_108
from term_timer.tests import test_solve_short


def draw(solve: Solve) -> str:
    """
    Draw everything there is to draw of a solve.

    Returns:
        The text.

    """
    output = io.StringIO()
    recorder = RichConsole(
        file=output, width=150, highlighter=None, theme=Theme(console_theme),
    )
    with patch('term_timer.interface.stats.console', recorder):
        StatisticsPrinter.detail(
            solve, show_highlights=True, show_doctor=True, show_cube=False,
            show_reconstruction=True, show_tps_graph=False,
            show_time_graph=False, show_fluency_graph=False,
            show_recognition_graph=False,
        )

    return output.getvalue()


class TestAnalysis(unittest.TestCase):
    """A solve learnt is drawn as the one that was analysed."""

    def test_same_drawing(self) -> None:
        """Nothing is missing, and nothing is analysed again."""
        for case in (
                test_solve_32.TestSolve32,
                test_solve_108.TestSolve108,
                test_solve_short.TestSolveShort,
        ):
            for method, orientation in (
                    ('cf4op', 'DF'), ('lbl', 'auto'), ('raw', 'auto'),
            ):
                sample = case()
                sample.setUp()
                stored = sample.solve.as_save

                analysed, learnt = Solve(**stored), Solve(**stored)
                analysed.method_name = method
                analysed.orientation = orientation
                data = json.loads(json.dumps(
                    spell_analysis(analysed), allow_nan=False,
                ))
                learn_analysis(learnt, data)

                with self.subTest(case, method=method), patch.object(
                        Analyser, '__init__', side_effect=AssertionError,
                ):
                    self.assertEqual(draw(learnt), draw(analysed))

    def test_without_moves(self) -> None:
        """There is nothing to say of a solve without its moves."""
        self.assertIsNone(spell_analysis(Solve(1, 10**10, 'R U')))
