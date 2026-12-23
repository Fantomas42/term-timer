"""Tests for the screen of a solve, and for the one of its reconstruction."""
import re
import unittest
from argparse import Namespace
from collections.abc import Generator
from contextlib import contextmanager
from functools import partial
from io import StringIO
from typing import Any
from typing import Final
from unittest.mock import patch

from cubing_algs.vcube import VCube
from rich.console import Console
from rich.style import Style
from rich.theme import Theme

from term_timer.constants import SECOND
from term_timer.interface.console import theme as console_theme
from term_timer.interface.design.screen import Screen
from term_timer.interface.report import SolveReporter
from term_timer.interface.screens.detail import BESIDE_WIDTH
from term_timer.interface.screens.detail import DetailView
from term_timer.interface.screens.detail import draw_detail
from term_timer.interface.screens.detail import plain_detail
from term_timer.interface.screens.reconstruction import draw_analysis
from term_timer.interface.screens.reconstruction import draw_moves
from term_timer.interface.screens.reconstruction import plain_analysis
from term_timer.interface.screens.reconstruction import step_colours
from term_timer.interface.screens.reconstruction import step_rows
from term_timer.interface.screens.scramble import draw_scrambled
from term_timer.interface.screens.scramble import scrambling
from term_timer.printer import print_cube_scrambled
from term_timer.solve import Solve
from term_timer.tests import test_solve_32
from term_timer.tests import test_solve_54
from term_timer.tests import test_solve_108
from term_timer.tests import test_solve_short
from term_timer.tests.test_interface_screens import DRAWN
from term_timer.tests.test_interface_screens import LONG_NAME
from term_timer.tests.test_interface_screens import THEMES
from term_timer.tests.test_interface_screens import CommandTestCase
from term_timer.tests.test_interface_screens import ScreenTestCase
from term_timer.tests.test_interface_screens import make_solves
from term_timer.tests.writing import save_solves

SCREENS: Final = 'term_timer.interface.screens'

SAMPLES: Final[dict[str, Any]] = {
    'whole': test_solve_54.TestSolve54,
    'cross with all the pairs': test_solve_32.TestSolve32,
    'pairs together': test_solve_108.TestSolve108,
    'short': test_solve_short.TestSolveShort,
}

# Moves of each step, then the remarks, as they always were written
MOVES: Final = {
    'whole': [
        "R2 . U . F L . U F2 U' B2 .",
        '',
        "U' R U R' U B U' B' . // F2L 05 Back Right +1 oHTM",
        "U F' U F U' F U F' . // F2L 15 Front Left",
        (
            "U2 . R U' R' . U . U' R U2 R' U F' U' F . "
            '// F2L 35 Front Right +4 oHTM'
        ),
        "U L U' L' U' B' U B . // F2L 26 Back Left",
        (
            "U' . M F U F' . U' F' L F l' . "
            '// OLL 32 (Anti-Couch) +1 pre-AUF +1 oHTM'
        ),
        (
            "R U R' U' R' F R2 U' R' U' R U R' . R R' F' U2 "
            '// PLL T +2 post-AUF +6 oHTM'
        ),
    ],
    'pairs together': [
        (
            "D' U' L' . R' . F D' F' . U' B U B' U B U' . B . B2 B' D' B' D . "
            "B' . R' B' R B' // Front Left, Front Right"
        ),
        '',
        (
            "U' B U . B . R D B D' B' R' B2 D B2 D' B' D B' d' . E' B . E2 "
            "B2 E2 B E' u // F2L 16 Back Left, Back Right +1 pre-AUF +22 oHTM"
        ),
        '',
        "U' // PLL Skipped +1 post-AUF",
    ],
    'short': ['R F R U R2', '', '', ''],
}

SHARE: Final = re.compile(r'\d\.\d%')


def sample(name: str, **changes: str) -> Solve:
    """
    Make one of the solves of the samples, analysed.

    Args:
        name: Its name.
        changes: Attributes to give it.

    Returns:
        The solve.

    """
    case = SAMPLES[name]()
    case.setUp()
    solve: Solve = case.solve
    for key, value in changes.items():
        setattr(solve, key, value)

    return solve


class TestReconstruction(ScreenTestCase):
    """The steps of a solve, their figures and their moves."""

    def test_moves(self) -> None:
        """The text of the moves is the one it always was."""
        for name, expected in MOVES.items():
            with self.subTest(name):
                self.assertEqual(
                    [
                        draw_moves(row, THEMES[0]).plain.replace('\xa0', ' ')
                        for row in step_rows(sample(name))
                    ],
                    expected,
                )

    def test_figures(self) -> None:
        """A file has every figure, a step skipped has none."""
        lines = plain_analysis(sample('cross with all the pairs'))

        self.assertEqual(lines[0], '# analysis, CF4OP')
        self.assertIn('Orientation  z2 // DF', lines)
        self.assertEqual(
            next(
                line.split() for line in lines if line.startswith('PLL')
            )[:12],
            ['PLL', '30', '3.35', '5.89%', '8.48', '14.94%', '11.83',
             '20.84%', '2.71', '3.77', '76%', '-'],
        )
        self.assertEqual(
            next(line.split() for line in lines if line.startswith('F2L')),
            ['F2L', *['-'] * 11, 'SKIP'],
        )

    def test_lost_turns(self) -> None:
        """A transition losing turns is told, on a screen and in a file."""
        solve = sample('whole')
        drawn = '\n'.join(
            line.plain for line in draw_analysis(solve, THEMES[0], 100)
        )
        last = plain_analysis(solve)[-1].split()

        self.assertIn('↳ +2 QTM lost in transition', drawn)
        self.assertEqual((last[0], last[11]), ('PLL', '2'))

    def test_triggers(self) -> None:
        """A trigger is coloured and underlined, without a background."""
        solve = sample('whole')
        for theme in THEMES:
            styles = [
                (line.plain[span.start:span.end], span.style)
                for line in draw_analysis(solve, theme, 100)
                for span in line.spans if isinstance(span.style, Style)
            ]
            underlined = {
                text for text, style in styles if style.underline
            }
            self.assertTrue({"R U R'", "U'"} & underlined)
            self.assertFalse([
                text for text, style in styles if style.bgcolor
            ])

    def test_colours(self) -> None:
        """Two pairs in a row never share their colour."""
        self.assertEqual(
            step_colours([
                'XXCross', 'F2L', 'F2L 2', 'F2L 4', 'OLL', 'PLL', 'RAW',
            ]),
            ['step-cross', 'step-f2l', 'step-f2l', 'step-f2l-even',
             'step-oll', 'step-pll', 'step'],
        )

    def test_methods(self) -> None:
        """Every method is drawn, with its own steps."""
        for method, names in (
                ('lbl', ['FL', 'SL', 'LL']), ('raw', ['RAW']),
        ):
            with self.subTest(method):
                solve = sample('whole', method_name=method)
                self.assertEqual(
                    [row.name for row in step_rows(solve)], names,
                )
                self.assertTrue(draw_analysis(solve, THEMES[0], 60))

    def test_without_moves(self) -> None:
        """There is no step in a solve made by hand."""
        self.assertEqual(step_rows(Solve(1, SECOND, "R U R'")), [])


class TestDetail(ScreenTestCase):
    """A solve, everything of it."""

    def check(self, solve: Solve) -> dict[int, str]:
        """
        Draw a solve, no word of its file missing at any width.

        Returns:
            The drawings by width.

        """
        view = DetailView()
        rows = step_rows(solve)
        found = scrambling(solve.scramble, solve.cube_size)
        # Read once: only the drawing depends on the width
        with (
                patch(
                    f'{ SCREENS }.reconstruction.step_rows', return_value=rows,
                ),
                patch(f'{ SCREENS }.scramble.scrambling', return_value=found),
        ):
            drawings = self.draw_all(partial(draw_detail, solve, view))
        lines = plain_detail(solve, view)
        self.assertNotRegex('\n'.join(lines), DRAWN)

        words = {
            word
            for line in lines[1:lines.index('')] for word in line.split()
            if word not in {'Time', 'Flag', 'Scrambled'}
        } | {
            word
            for row in rows
            for word in draw_moves(row, THEMES[0]).plain.split()
        }
        for width, text in drawings.items():
            # A long name is folded after its hyphens
            whole = ''.join(re.sub(r'[│─╭╮╰╯]', '', text).split())
            self.assertFalse(
                {word for word in words if word not in whole}, width,
            )
            # The shares of the recognition and of the execution leave
            # together, once there is no more room for them
            steps = [
                line for line in text.splitlines()
                if re.search(r'(OLL|PLL) +\d', line) and SHARE.search(line)
            ]
            for line in steps:
                self.assertIn(
                    len(SHARE.findall(line)), {3} if width >= 70 else {1, 3},
                    width,
                )

        return drawings

    def test_whole(self) -> None:
        """A solve on a cube, whose session has a long name."""
        drawings = self.check(sample('whole', session=LONG_NAME))

        first = drawings[BESIDE_WIDTH].splitlines()[0]
        self.assertIn('Solve #', first)
        self.assertIn('Reconstruction', first)
        self.assertNotIn(
            'Reconstruction', drawings[BESIDE_WIDTH - 1].splitlines()[0],
        )

    def test_skipped_steps(self) -> None:
        """A cross with all the pairs, then no orientation to do."""
        drawings = self.check(sample('cross with all the pairs'))
        for text in drawings.values():
            self.assertEqual(text.count('Skipped'), 2)

    def test_pairs_together(self) -> None:
        """Two pairs in one step, and a last step without a time."""
        self.check(sample('pairs together'))

    def test_short(self) -> None:
        """Five moves, everything else being skipped."""
        self.check(sample('short'))

    def test_dnf(self) -> None:
        """A DNF is rebuilt, and is not judged."""
        solve = sample('whole', flag='DNF')
        for text in self.check(solve).values():
            self.assertIn('DNF', text.splitlines()[0])
            self.assertIn('Reconstruction', text)
            self.assertNotIn('Grade', text)
        self.assertIn(
            ['Flag', 'DNF'],
            [line.split() for line in plain_detail(solve, DetailView())],
        )

    def test_by_hand(self) -> None:
        """A big cube without its moves, a +2 and a comment."""
        drawings = self.check(Solve(
            1_700_000_000, 83 * SECOND, "Rw U2 3Fw' D", '+2', cube_size=5,
            solve_id=12, comment='two words\nand another line\n',
        ))
        for text in drawings.values():
            self.assertRegex(
                text.splitlines()[0], r'Solve #12  01:23\.000 \+2',
            )
            self.assertNotIn('Reconstruction', text)
            self.assertNotIn('Grade', text)

    def test_view(self) -> None:
        """The cube and the reconstruction can be left out."""
        solve = sample('whole')
        for view, cube, steps in (
                (DetailView(cube=False), False, True),
                (DetailView(reconstruction=False), True, False),
        ):
            drawn = '\n'.join(
                line.plain for line in draw_detail(solve, view, THEMES[0], 160)
            )
            lines = '\n'.join(plain_detail(solve, view))
            with self.subTest(view):
                self.assertIs('Scrambled' in lines, cube)
                self.assertIs(bool(re.search(r' [URFDLB] {4}', drawn)), cube)
                self.assertIs('Reconstruction' in drawn, steps)
                self.assertIs('cubedb.net' in drawn, steps)
                self.assertIs('cubedb.net' in lines, steps)

    def test_cube_of_a_file(self) -> None:
        """The cube is a column a face, a row being a line."""
        lines = plain_detail(Solve(1, SECOND, 'R'), DetailView())
        start = lines.index('') + 1

        self.assertEqual(
            [line.split() for line in lines[start:]],
            [['U', 'R', 'F', 'D', 'L', 'B'],
             *[['UUF', 'RRR', 'FFD', 'DDB', 'LLL', 'UBB']] * 3],
        )

    def test_links(self) -> None:
        """The three pages are links on a screen, addresses in a file."""
        solve = sample('whole')
        links = {
            span.style.link
            for line in draw_detail(solve, DetailView(), THEMES[0], 100)
            for span in line.spans if isinstance(span.style, Style)
        }
        lines = plain_detail(solve, DetailView())

        for page in (
                solve.link_term_timer, solve.link_alg_cubing,
                solve.link_cube_db,
        ):
            self.assertIn(page, links)
            self.assertTrue(any(line.endswith(page) for line in lines))

    def test_stored_texts(self) -> None:
        """What was stored is shown, and never interpreted."""
        hostile = 'a\x1b]52;c;SGk=\x1b\\ [/bold] [link=x]y[/link]'
        solve = Solve(
            1_700_000_000, SECOND, 'R U', comment=hostile,
            session='x[/bold]\x1bc',
        )
        output = StringIO()
        screen = Screen(Console(
            file=output, force_terminal=True, width=100,
        ))
        view = DetailView(cube=False)
        screen.present(
            partial(draw_detail, solve, view),
            partial(plain_detail, solve, view),
        )

        for text in (
                output.getvalue(), '\n'.join(plain_detail(solve, view)),
        ):
            self.assertNotIn('\x1b]', text)
            self.assertNotIn('\x1bc', text)
            self.assertIn('[link=x]y[/link]', text)
            self.assertIn('x[/bold]', text)


class TestScrambled(ScreenTestCase):
    """A cube scrambled, before a solve or in its detail."""

    def test_edges_oriented(self) -> None:
        """What the scramble does is told after the cube."""
        for moves, marked in (('R U', True), ("F R U R' U' F'", False)):
            solve = Solve(1, SECOND, moves)
            cube = VCube()
            cube.rotate(solve.scramble)
            drawings = self.draw_all(
                partial(draw_scrambled, cube, solve.scramble, 'UF'),
            )
            for text in drawings.values():
                last = text.splitlines()[-1]
                self.assertRegex(last, r'\d%')
                self.assertIs(last.endswith(' EO'), marked)

    def test_redirected(self) -> None:
        """A file gets the letters of the cube, and no colour."""
        output = StringIO()
        solve = Solve(1, SECOND, 'R U')
        cube = VCube()
        cube.rotate(solve.scramble)
        with patch(
                'term_timer.printer.SCREEN',
                Screen(Console(file=output, width=80)),
        ):
            print_cube_scrambled(cube, 'auto', solve.scramble)

        self.assertNotIn('\x1b', output.getvalue())
        self.assertIn('%', output.getvalue())


class TestDetailCommand(CommandTestCase):
    """The command, and what follows a solve."""

    @staticmethod
    @contextmanager
    def solve_screens(width: int) -> Generator[StringIO]:
        """
        Record what is written of a solve.

        Yields:
            The output, a file when the width is zero.

        """
        output = StringIO()
        console = Console(
            file=output, force_terminal=bool(width), width=width or 80,
            color_system=None, highlighter=None, theme=Theme(console_theme),
        )
        with (
                patch('term_timer.interface.stats.SCREEN', Screen(console)),
                patch('term_timer.interface.stats.console', console),
                patch('term_timer.interface.report.SCREEN', Screen(console)),
        ):
            yield output

    def test_command(self) -> None:
        """An unknown number is told, the other solves being shown."""
        save_solves(3, '', make_solves(10, 12), directory=self.directory)
        for width, first in ((0, '# detail, 3x3x3, #2'), (100, '╭─ ● Solve')):
            with (
                    self.subTest(width=width),
                    self.solve_screens(width) as shown,
            ):
                code, told = self.run_tool('detail', '9', '2', width=width)
                self.assertEqual(code, 0)
                self.assertIn('Invalid solve #9', told)
                self.assertTrue(shown.getvalue().startswith(first))

    def test_after_a_solve(self) -> None:
        """The reconstruction is shown if asked, without its links."""
        solve = sample('whole')
        reporter = SolveReporter()
        vars(reporter).update(vars(Namespace(
            show_time_graph=False, show_tps_graph=False,
            show_fluency_graph=False, show_recognition_graph=False,
            show_highlights=False, show_doctor=False, free_play=False,
            counter=7, console=Console(
                file=StringIO(), theme=Theme(console_theme),
            ),
        )))
        for shown in (True, False):
            reporter.show_reconstruction = shown
            with self.subTest(shown=shown), self.solve_screens(100) as output:
                reporter.analysis_line(solve)
                text = output.getvalue()
                self.assertIs('Analysis CF4OP' in text, shown)
                self.assertNotIn('cubedb.net', text)


if __name__ == '__main__':
    unittest.main()
