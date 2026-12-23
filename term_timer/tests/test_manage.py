"""Tests for the changes of solves asked at the terminal."""
import unittest
from typing import TYPE_CHECKING
from unittest.mock import Mock
from unittest.mock import patch

from rich.text import Text

from term_timer.client.writing import SolveWriter
from term_timer.client.writing import WritingError
from term_timer.constants import SECOND
from term_timer.manage import SolveManager

if TYPE_CHECKING:
    from term_timer.solve import SolveData

HOSTILE = 'a\x1b]52;c;SGk=\x1b\\ [/bold] [link=x]y[/link]'


class TestSolveManager(unittest.TestCase):
    """What is shown, asked, and sent to the daemon."""

    def setUp(self) -> None:
        """Make a session of three solves, the last one on a cube."""
        self.stack: list[SolveData] = [
            {'date': 1700000000 + rank, 'time': 10 * SECOND, 'scramble': 'R U'}
            for rank in range(3)
        ]
        self.stack[2]['moves'] = "U'@0 R'@900"
        self.writer = Mock(SolveWriter)
        patcher = patch('term_timer.manage.console')
        self.console = patcher.start()
        self.addCleanup(patcher.stop)

    def manager(self, solve_id: int, session: str = 'default') -> SolveManager:
        """
        Show a solve.

        Returns:
            What manages it.

        """
        return SolveManager(self.writer, 3, session, solve_id, self.stack)

    @property
    def printed(self) -> str:
        """All that was printed."""
        return '\n'.join(
            str(call.args[0]) for call in self.console.print.call_args_list
        )

    def test_update_comment_prompt(self) -> None:
        """The prompt neither breaks on a tag nor carries a sequence."""
        self.console.input.return_value = 'n'
        self.manager(1).update_comment(HOSTILE)

        prompt = Text.from_markup(self.console.input.call_args.args[0]).plain

        self.assertNotIn('\x1b', prompt)
        self.assertIn('[link=x]y[/link]', prompt)

    def test_only_yes_writes(self) -> None:
        """Anything but ``y`` leaves the solve alone."""
        for answer in ('', 'n', 'Y', 'yes', 'o'):
            with self.subTest(answer=answer):
                self.console.input.return_value = answer
                manager = self.manager(1)
                manager.delete()
                manager.update_flag('DNF')
                manager.update_comment('x')

                self.writer.write.assert_not_called()
                self.assertFalse(manager.failed)

    def test_solve_designated(self) -> None:
        """The number asked for is the one of the file, with its date."""
        self.console.input.return_value = 'y'
        for solve_id, rank in ((1, 1), (3, 3), (0, 3), (-1, 2), (-2, 1)):
            with self.subTest(solve_id=solve_id):
                self.manager(solve_id, 'soir').delete()

                self.writer.write.assert_called_with(
                    'solves.delete', cube_size=3, session='soir',
                    id=rank, date=1699999999 + rank,
                )

    def test_no_such_solve(self) -> None:
        """A number out of the session asks nothing."""
        for solve_id in (4, -3):
            with self.subTest(solve_id=solve_id):
                manager = self.manager(solve_id)
                manager.display_solve()
                manager.delete()
                manager.update_flag('DNF', yes=True)
                manager.update_comment('x', yes=True)

                self.assertEqual(self.printed, f'Invalid solve #{ solve_id }')
                self.console.reset_mock()
        self.console.input.assert_not_called()
        self.writer.write.assert_not_called()

    def test_flag(self) -> None:
        """OK is no flag at all, and a cube decides of its own."""
        self.manager(1).update_flag('OK', yes=True)
        self.writer.write.assert_called_once_with(
            'solves.edit', cube_size=3, session='', id=1,
            date=1700000000, flag='',
        )

        self.writer.reset_mock()
        self.manager(3).update_flag('DNF', yes=True)
        self.writer.write.assert_not_called()
        self.assertIn('the recorded moves are authoritative', self.printed)

    def test_not_written(self) -> None:
        """A refusal is told, and never a success."""
        self.console.input.return_value = 'y'
        self.writer.write.side_effect = WritingError('The session changed')
        manager = self.manager(1)
        manager.delete()

        self.assertTrue(manager.failed)
        self.assertEqual(self.printed, '😱 The session changed')
