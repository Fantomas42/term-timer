"""Tests for manage."""
import unittest
from unittest.mock import patch

from rich.text import Text

from term_timer.constants import SECOND
from term_timer.manage import SolveManager
from term_timer.solve import Solve

HOSTILE = 'a\x1b]52;c;SGk=\x1b\\ [/bold] [link=x]y[/link]'


class TestSolveManagerStoredMarkup(unittest.TestCase):
    """The confirmation of a new comment shows it literally."""

    def test_update_comment_prompt(self) -> None:
        """The prompt neither breaks on a tag nor carries a sequence."""
        solve = Solve(1700000000, 10 * SECOND, 'R U', '')

        with (
                patch('term_timer.manage.load_solves', return_value=[solve]),
                patch('term_timer.manage.console') as printer,
        ):
            printer.input.return_value = 'n'
            SolveManager(3, 'default', 1).update_comment(HOSTILE)

        prompt = Text.from_markup(printer.input.call_args.args[0]).plain

        self.assertNotIn('\x1b', prompt)
        self.assertIn('[link=x]y[/link]', prompt)
