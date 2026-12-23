"""Tests for the browse detail panel rendering."""
import unittest
from unittest.mock import patch

from rich.style import Style
from textual.widgets import RichLog

from term_timer.browse.app import BrowseApp
from term_timer.browse.panels.detail import DetailPanel
from term_timer.config import DISPLAY_CONFIG
from term_timer.solve import Solve
from term_timer.tests import test_solve_54


def make_solve() -> Solve:
    """
    Make a solve with its moves.

    Returns:
        The solve.

    """
    sample = test_solve_54.TestSolve54()
    sample.setUp()

    return sample.solve


class TestRenderDetail(unittest.TestCase):
    """Tests for DetailPanel.render_detail."""

    def test_solve_with_moves(self) -> None:
        """Everything of the detail is there, colours included."""
        lines = DetailPanel.render_detail(make_solve(), 90)
        text = '\n'.join(line.plain for line in lines)

        for word in (
                'Scramble', 'Reconstruction', 'F2L 05', 'Highlights',
                'Diagnostics',
        ):
            self.assertIn(word, text)
        # No colour is a name, which only the console of the CLI knows
        for line in lines:
            for span in line.spans:
                self.assertIsInstance(span.style, Style)

    def test_choices(self) -> None:
        """What the configuration hides is hidden here too."""
        titles = {
            'reconstruction': 'Reconstruction',
            'time_graph': 'Time of each move',
            'tps_graph': 'Turns per second',
            'fluency_graph': 'Fluency ─',
            'recognition_graph': 'Recognition and execution',
            'highlights': 'Highlights',
            'doctor': 'Diagnostics',
        }
        solve = make_solve()
        for chosen in (None, *titles):
            with patch.dict(
                    DISPLAY_CONFIG,
                    {'scramble': False}
                    | {name: name == chosen for name in titles},
            ):
                text = '\n'.join(
                    line.plain
                    for line in DetailPanel.render_detail(solve, 90)
                )
            with self.subTest(chosen):
                for name, title in titles.items():
                    self.assertIs(title in text, name == chosen)

    def test_solve_without_moves(self) -> None:
        """A solve made by hand has nothing to analyse."""
        text = '\n'.join(
            line.plain for line in DetailPanel.render_detail(
                Solve(1700000000, 10**10, 'F R U'), 60,
            )
        )

        self.assertIn('F R U', text)
        self.assertNotIn('Reconstruction', text)
        self.assertNotIn('Highlights', text)


class TestDetailPanel(unittest.IsolatedAsyncioTestCase):
    """The panel, in the application."""

    async def test_display(self) -> None:
        """The cube is in the panel, and no line is folded by it."""
        solve = make_solve()
        app = BrowseApp()
        async with app.run_test(size=(110, 40)) as pilot:
            await pilot.pause()
            panel = app.query_one(DetailPanel)
            panel.display_solve(solve, 1, 3)
            await pilot.pause()

            log = panel.query_one(RichLog)
            lines = [line.text for line in log.lines]
            width = log.scrollable_content_region.width
        drawn = [
            line.plain for line in DetailPanel.render_detail(solve, width)
        ]

        self.assertEqual(lines, drawn)
        self.assertTrue(any('%' in line and ' F ' in line for line in lines))
