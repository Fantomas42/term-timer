"""Tests for the analysis of a solve sent and learnt again."""
import json
import unittest
from unittest.mock import patch

from term_timer.analysis import learn_analysis
from term_timer.analysis import spell_analysis
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.detail import DetailView
from term_timer.interface.screens.detail import draw_detail
from term_timer.interface.screens.detail import plain_detail
from term_timer.methods.base import Analyser
from term_timer.solve import Solve
from term_timer.tests import test_solve_32
from term_timer.tests import test_solve_108
from term_timer.tests import test_solve_short

THEME = TerminalTheme('nuit', {})


def draw(solve: Solve) -> list[str]:
    """
    Draw everything there is to draw of a solve, and write it for a file.

    Returns:
        The lines, their colours included.

    """
    view = DetailView()

    return [
        *(line.markup for line in draw_detail(solve, view, THEME, 150)),
        *plain_detail(solve, view),
        solve.highlights(), solve.diagnostics(),
    ]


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
