"""Tests for the plain text, what a screen becomes in a file."""
import unittest

from rich.text import Text

from term_timer.interface.design.bricks.table import Column
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain
from term_timer.interface.design.plain import plain_heading
from term_timer.interface.design.plain import plain_sheet
from term_timer.interface.design.plain import plain_table
from term_timer.interface.design.theme import TerminalTheme

THEME = TerminalTheme('nuit', {})


class TestPlain(unittest.TestCase):
    """Data without a screen."""

    def test_content(self) -> None:
        """A content is one line of words, without a code nor a colour."""
        for content, expected in (
                (paint(THEME, ('00:31.482', 'bold text')), '00:31.482'),
                (hold('R U'), 'R U'),
                ('one\n  two\tthree ', 'one two three'),
                ('[b]x[/b] :x:', '[b]x[/b] :x:'),
                ('\x1b[31mred\x07', '[31mred'),
                ('', ''),
        ):
            self.assertEqual(plain(content), expected)

    def test_heading(self) -> None:
        """What was asked is told first."""
        self.assertEqual(
            plain_heading('stats', '3x3x3', 'all sessions'),
            '# stats, 3x3x3, all sessions',
        )
        self.assertEqual(plain_heading('index'), '# index')

    def test_table(self) -> None:
        """Every column stays, whole, and an empty cell is still one."""
        columns = [
            Column('#', right=True), Column('Session', fold=4),
            Column('TPS', right=True, rank=3), Column('Comment'),
        ]
        long = 'x' * 200
        lines = plain_table(columns, [
            ['7', Text('漢字'), '', 'two  spaces'],
            ['1197', 'default', '4.14', long],
        ])

        self.assertEqual(lines, [
            '   #  Session   TPS  Comment',
            '   7  漢字        -  two spaces',
            f'1197  default  4.14  { long }',
        ])
        self.assertEqual({len(line.split('  ')[-1]) for line in lines},
                         {7, 10, 200})

    def test_empty_table(self) -> None:
        """Without a row, the titles are left."""
        self.assertEqual(
            plain_table([Column('A'), Column('B')], []), ['A  B'],
        )

    def test_missing_cell(self) -> None:
        """A row that does not match the columns is an error."""
        with self.assertRaises(ValueError):
            plain_table([Column('A'), Column('B')], [['1']])

    def test_sheet(self) -> None:
        """Labels are aligned, a value being whole."""
        self.assertEqual(
            plain_sheet([('Mean', '00:31.482'), ('Best single', '')]),
            ['Mean         00:31.482', 'Best single  -'],
        )
        self.assertEqual(plain_sheet([]), [])


if __name__ == '__main__':
    unittest.main()
