"""Tests for manage."""
import io
import unittest
from unittest.mock import patch

from rich.console import Console as RichConsole
from rich.text import Text
from rich.theme import Theme

from term_timer.constants import SECOND
from term_timer.interface.console import theme as console_theme
from term_timer.manage import SessionManager
from term_timer.manage import SolveManager
from term_timer.solve import Solve

HOSTILE = 'a\x1b]52;c;SGk=\x1b\\ [/bold] [link=x]y[/link]'


class TestSessionManagerStoredMarkup(unittest.TestCase):
    """The session index shows session names, never interprets them."""

    def test_index_session_name(self) -> None:
        """A session name carries no terminal sequence nor tag."""
        solve = Solve(1700000000, 10 * SECOND, 'R U', '', session=HOSTILE)
        output = io.StringIO()
        recorder = RichConsole(
            file=output, record=True, force_terminal=True, width=200,
            highlighter=None, theme=Theme(console_theme),
        )

        with (
                patch('term_timer.manage.CUBE_SIZES', [3]),
                patch(
                    'term_timer.manage.load_all_solves',
                    return_value=[solve],
                ),
                patch('term_timer.manage.console', recorder),
        ):
            SessionManager.index()

        self.assertNotIn('\x1b]52', output.getvalue())
        self.assertIn('[/Bold]', recorder.export_text())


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
