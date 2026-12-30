"""Tests for the commands which change solves and give scrambles."""
import tempfile
import unittest
from argparse import Namespace
from functools import partial
from io import StringIO
from pathlib import Path
from unittest.mock import AsyncMock
from unittest.mock import patch

from cubing_algs.vcube import VCube
from rich.console import Console

from term_timer.arguments import get_parser
from term_timer.client.consultation import ConsultationError
from term_timer.constants import DNF
from term_timer.constants import PLUS_TWO
from term_timer.constants import SECOND
from term_timer.constants import SolveFlag
from term_timer.in_out import load_scrambles
from term_timer.interface.design.screen import Screen
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.scramble import Numbered
from term_timer.interface.screens.scramble import draw_numbered
from term_timer.interface.screens.scramble import scrambling
from term_timer.interface.screens.summary import draw_summary
from term_timer.interface.screens.summary import plain_summary
from term_timer.scripts.commands import manage as manage_module
from term_timer.scripts.commands.manage import import_solves
from term_timer.scripts.commands.manage import manage
from term_timer.scripts.commands.manage import merge_sessions
from term_timer.scripts.commands.timer import timer
from term_timer.solve import Solve
from term_timer.tests.test_interface_screens import DRAWN
from term_timer.tests.test_interface_screens import ScreenTestCase


def write_scrambles(*arguments: str, width: int = 0) -> str:
    """
    Run ``scramble``.

    Args:
        arguments: Its command line.
        width: Columns of the terminal, none for a file.

    Returns:
        What is written.

    """
    output = StringIO()
    options = get_parser().parse_args(['scramble', *arguments])
    with patch('term_timer.manage.SCREEN', Screen(Console(
            file=output, force_terminal=bool(width), width=width or 80,
            color_system=None,
    ))), patch('sys.stdout', output):
        manage('scramble', options)

    return output.getvalue()


class TestScrambles(ScreenTestCase):
    """The scrambles made for elsewhere."""

    def test_read_again(self) -> None:
        """A file gives its scrambles back, and only them."""
        for size in ('2', '3', '4', '7'):
            for shown in ((), ('-p',)):
                written = write_scrambles('3', '-r', 'x', '-c', size, *shown)
                with (
                        self.subTest(size=size, shown=shown),
                        tempfile.TemporaryDirectory() as directory,
                ):
                    path = Path(directory) / 'series.txt'
                    path.write_text(written, 'utf-8')
                    scrambles = [str(moves) for moves in load_scrambles(path)]
                    lines = [
                        line for line in written.splitlines()
                        if not line.startswith('//')
                    ]

                    self.assertEqual(len(scrambles), 3)
                    self.assertNotRegex(written, DRAWN)
                    for rank, (moves, line) in enumerate(
                            zip(scrambles, lines, strict=True), 1,
                    ):
                        self.assertRegex(
                            line,
                            rf'^Scramble #{ rank }: { moves } '
                            r'// \d+ HTM [\d.]+%( EO)?$',
                        )
                    # The titles of the faces, then their rows
                    self.assertEqual(
                        written.count('\n//'),
                        3 * (int(size) + 1) if shown else 0,
                    )

    def test_drawn(self) -> None:
        """A scramble is whole at any width, its cube under it."""
        moves = Solve(0, SECOND, "F R U R' U' F' " * 4).scramble
        state = VCube()
        state.rotate(moves)
        for cube in (None, state):
            view = Numbered(12, moves, scrambling(moves, 3), cube)
            for text in self.draw_all(partial(draw_numbered, view)).values():
                words = text.split()
                self.assertEqual(
                    words[2:26], str(moves).split(),
                )
                self.assertIn('// 24 HTM ', text)
                self.assertIs(len(words) > 31, cube is not None)

    def test_markdown(self) -> None:
        """A document is the same, whoever reads it."""
        arguments = ('2', '-r', 'x', '-p', '-l', '-s', '-f', 'markdown')
        written = write_scrambles(*arguments)

        self.assertEqual(written.count('## Scramble #'), 2)
        self.assertEqual(written.count('```'), 4)
        self.assertTrue(written.endswith('---\n'))

    def test_markdown_options(self) -> None:
        """What was asked of the scrambles is written with them."""
        for option, told in (
                (('-n', '5'), '- Iterations: 5'),
                (('--easy-cross',), '- Easy Cross: Yes'),
                (('--x-cross',), '- X-Cross: Yes'),
                (('--edges-oriented',), '- Edges Oriented: Yes'),
                ((), ''),
        ):
            with self.subTest(option):
                written = write_scrambles('1', '-f', 'markdown', *option)
                self.assertIn(told, written)
                self.assertEqual('Customization' in written, bool(option))
                self.assertNotIn('Cube Visualization', written)


class TestSummary(ScreenTestCase):
    """The solve shown before it is changed."""

    def test_facts(self) -> None:
        """Its time, its date and its flag, then what its moves tell."""
        cases: tuple[tuple[SolveFlag, str], ...] = (
            ('', ''), (DNF, ''), (PLUS_TWO, ''),
            ('', "U'@0 F@300 F'@600 R'@1200"),
        )
        for flag, moves in cases:
            solve = Solve(
                1_700_000_000, 12 * SECOND, 'R U', flag, moves=moves,
            )
            with self.subTest(flag=flag, moves=moves):
                lines = plain_summary('Solve #7', solve)
                self.assertRegex(
                    lines[0],
                    r'^Solve #7  00:12\.000  2023-11-1\d \d\d:\d\d'
                    + (f'  { flag }$'.replace('+', r'\+') if flag else '$'),
                )
                self.assertEqual(len(lines), 2 if moves else 1)
                facts = [
                    *lines[0].split('  '),
                    *(text for text, _ in solve.report_parts),
                ]
                drawings = self.draw_all(
                    partial(draw_summary, 'Solve #7', solve),
                )
                for text in drawings.values():
                    for fact in facts:
                        self.assertIn(fact, text)

    def test_link(self) -> None:
        """The number leads to the page of the solve."""
        solve = Solve(1, SECOND, 'R U', solve_id=7, cube_size=3)
        first = draw_summary('Solve #7', solve, TerminalTheme('', {}), 80)[0]
        links = [getattr(span.style, 'link', None) for span in first.spans]

        self.assertIn(solve.link_term_timer, links)

    def test_merge_without_daemon(self) -> None:
        """A merge nobody answers to says why, away from the solves."""
        output, error = StringIO(), StringIO()
        with (
                patch.object(
                    manage_module, 'convert',
                    side_effect=ConsultationError('The daemon is gone'),
                ),
                patch.object(manage_module, 'SCREEN', Screen(
                    Console(file=output),
                )),
                patch('sys.stderr', error),
        ):
            self.assertEqual(merge_sessions(['a.json']), 1)
        self.assertEqual(output.getvalue(), '')
        self.assertIn('The daemon is gone', error.getvalue())


class TestAside(unittest.IsolatedAsyncioTestCase):
    """What goes wrong is never written among the solves."""

    def test_conversion(self) -> None:
        """A file which is no session is told on the error output."""
        for run, answer, solves, told in (
                (partial(import_solves, 'a.csv'), {'recognised': False}, None,
                 'Invalid export format\n'),
                (partial(merge_sessions, ['a.json', 'b.json']),
                 {'missing': [1]}, '[]\n', 'Invalid solve file "b.json"\n'),
        ):
            convert = AsyncMock(return_value=(answer, []))
            output, error = StringIO(), StringIO()
            with (
                    self.subTest(told),
                    patch.object(manage_module, 'convert', convert),
                    patch('sys.stdout', output), patch('sys.stderr', error),
                    patch.object(manage_module, 'SCREEN', Screen()),
            ):
                self.assertEqual(run(), int(solves is None))
                self.assertEqual(output.getvalue(), solves or '')
                self.assertEqual(error.getvalue(), told)

    async def test_no_scrambles(self) -> None:
        """A file without a scramble starts nothing."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'series.txt'
            path.write_text('// R U R\n\nnothing\n', 'utf-8')
            output = StringIO()
            with patch(
                    'term_timer.scripts.commands.timer.SCREEN',
                    Screen(Console(file=output)),
            ):
                code = await timer(Namespace(
                    session='', replay='', scrambles_file=str(path),
                ))

        self.assertEqual(
            (code, output.getvalue()), (0, 'No scrambles in series.txt.\n'),
        )

    async def test_nothing_to_edit(self) -> None:
        """An edition changing nothing says what it takes."""
        output = StringIO()
        with patch.object(
                manage_module, 'SCREEN', Screen(Console(file=output)),
        ):
            code = manage('edit', Namespace(flag='', comment=''))
        self.assertEqual(code, 0)
        self.assertIn('use --flag or --comment', output.getvalue())
        self.assertEqual(manage('nothing', Namespace()), 0)


if __name__ == '__main__':
    unittest.main()
