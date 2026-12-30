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

from term_timer.constants import SECOND
from term_timer.doctor import DiagnosticSeverity
from term_timer.interface.design.screen import Screen
from term_timer.interface.report import SolveReporter
from term_timer.interface.screens import detail
from term_timer.interface.screens.analysis import draw_analysis
from term_timer.interface.screens.analysis import plain_analysis
from term_timer.interface.screens.detail import BESIDE_WIDTH
from term_timer.interface.screens.detail import CARD_WIDTH
from term_timer.interface.screens.detail import DetailView
from term_timer.interface.screens.detail import draw_detail
from term_timer.interface.screens.detail import plain_detail
from term_timer.interface.screens.findings import draw_diagnostics
from term_timer.interface.screens.findings import plain_diagnostics
from term_timer.interface.screens.reconstruction import draw_moves
from term_timer.interface.screens.reconstruction import step_colours
from term_timer.interface.screens.reconstruction import step_rows
from term_timer.interface.screens.scramble import draw_scrambled
from term_timer.interface.screens.scramble import scrambling
from term_timer.interface.screens.solve_graphs import GraphsView
from term_timer.interface.screens.solve_graphs import draw_graphs
from term_timer.interface.screens.solve_graphs import plain_graphs
from term_timer.interface.screens.solve_graphs import timed_moves
from term_timer.interface.screens.solve_graphs import turned_rows
from term_timer.interface.stats import SolveStatisticsReporter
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

# The steps and nothing else, for what is told of them
NO_GRAPH: Final = GraphsView(
    time=False, tps=False, fluency=False, recognition=False,
)
STEPS: Final = DetailView(graphs=NO_GRAPH, highlights=False, doctor=False)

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
        lines = plain_analysis(sample('cross with all the pairs'), STEPS)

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
            line.plain for line in draw_analysis(solve, STEPS, THEMES[0], 100)
        )
        last = plain_analysis(solve, STEPS)[-1].split()

        self.assertIn('↳ +2 QTM lost in transition', drawn)
        self.assertEqual((last[0], last[11]), ('PLL', '2'))

    def test_triggers(self) -> None:
        """A trigger is coloured and underlined, without a background."""
        solve = sample('whole')
        for theme in THEMES:
            styles = [
                (line.plain[span.start:span.end], span.style)
                for line in draw_analysis(solve, STEPS, theme, 100)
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
                self.assertTrue(draw_analysis(solve, STEPS, THEMES[0], 60))

    def test_without_moves(self) -> None:
        """There is no step in a solve made by hand."""
        self.assertEqual(step_rows(Solve(1, SECOND, "R U R'")), [])

    def test_nothing_analysed(self) -> None:
        """A solve made by hand draws no analysis, in a file either."""
        solve = Solve(1, SECOND, "R U R'")
        self.assertEqual(draw_analysis(solve, STEPS, THEMES[0], 100), [])
        self.assertEqual(plain_analysis(solve, STEPS), [])
        self.assertEqual(timed_moves(solve, []), [])

    def test_held_as_scrambled(self) -> None:
        """Without a rotation to hold the cube, none is told."""
        solve = sample('whole', orientation='UF')
        self.assertFalse(solve.orientation_moves)
        drawn = '\n'.join(
            line.plain for line in draw_analysis(solve, STEPS, THEMES[0], 100)
        )
        self.assertNotIn('Orientation', drawn)
        self.assertNotIn(
            'Orientation', '\n'.join(plain_analysis(solve, STEPS)),
        )
        self.assertNotIn('// Orientation', solve.method_text)


class TestDetail(ScreenTestCase):
    """A solve, everything of it."""

    def check(self, solve: Solve) -> dict[int, str]:
        """
        Draw a solve, no word of its file missing at any width.

        Returns:
            The drawings by width.

        """
        view = STEPS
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

        # Whole values, with their labels, and whole steps: a letter alone
        # would be found anywhere
        facts = [
            ''.join(line.split()) for line in lines[1:lines.index('')]
            if line.split()[0] not in {'Time', 'Flag', 'Scrambled'}
        ]
        moves = [
            ''.join(draw_moves(row, THEMES[0]).plain.split()) for row in rows
        ]
        for width, text in drawings.items():
            drawn = text.splitlines()
            card = steps = drawn
            if rows and width >= BESIDE_WIDTH:
                card = [line[:CARD_WIDTH] for line in drawn]
                steps = [line[CARD_WIDTH:] for line in drawn]
            for column, expected in ((card, facts), (steps, moves)):
                # A long name is folded after its hyphens
                whole = ''.join(
                    re.sub(r'[│─╭╮╰╯]', '', ''.join(column)).split(),
                )
                self.assertFalse(
                    [part for part in expected if part not in whole], width,
                )
            # The shares of the recognition and of the execution leave
            # together, once there is no more room for them
            for line in drawn:
                if not (
                        re.search(r'(OLL|PLL) +\d', line)
                        and SHARE.search(line)
                ):
                    continue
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
                (STEPS._replace(cube=False), False, True),
                (STEPS._replace(reconstruction=False), True, False),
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

    def test_tones(self) -> None:
        """A count goes from fine to bad, a share is judged by a method."""
        self.assertEqual(
            [detail.count(value, 2, 5)[0] for value in (0, 2, 3, 6)],
            [('None', 'good'), ('2', 'good'), ('3', 'caution'), ('6', 'bad')],
        )
        self.assertEqual(
            detail.share(Solve(1, SECOND, 'R'), 'execution', SECOND, 50.0),
            [('00:01.000', 'text'), (' 50.00%', 'dim')],
        )

    def test_rotations(self) -> None:
        """The rotations are counted when there are some."""
        for moves, told in (
                ("R@0 U@500 y@700 R'@1000", True), ("R@0 U@500 R'@1000", False),
        ):
            solve = Solve(1, SECOND, "R U R'", moves=moves)
            with self.subTest(moves=moves):
                self.assertEqual(
                    'Rotations' in '\n'.join(plain_detail(solve, STEPS)), told,
                )


class TestGraphs(ScreenTestCase):
    """The graphs of a solve, whatever is asked of it."""

    TITLES: Final = {
        'time': 'Time of each move',
        'tps': 'Turns per second',
        'fluency': 'Fluency',
        'recognition': 'Recognition and execution',
    }

    COLUMNS: Final = {
        'time': ['Number', 'Move', 'Elapsed', 'Step'],
        'tps': ['Step', 'TPS', 'eTPS'],
        'fluency': ['Step', 'Fluency'],
        'recognition': ['Step', 'Reco', 'Exec'],
    }

    def test_alone(self) -> None:
        """Each graph is drawn alone, every step being named."""
        solve = sample('whole')
        rows = turned_rows(solve)
        with patch(
                f'{ SCREENS }.solve_graphs.step_rows', return_value=rows,
        ):
            for name, title in self.TITLES.items():
                view = NO_GRAPH._replace(**{name: True})
                with self.subTest(name):
                    drawings = self.draw_all(partial(draw_graphs, solve, view))
                    for text in drawings.values():
                        self.assertTrue(text.startswith(title))
                        for other in self.TITLES.values():
                            self.assertIs(f'{ other } ─' in text,
                                          other == title)
                        for row in rows:
                            self.assertIn(row.name, text)
                    lines = plain_graphs(solve, view)
                    self.assertNotRegex('\n'.join(lines), DRAWN)
                    self.assertEqual(lines[0].split(), self.COLUMNS[name])
                    self.assertEqual(len(lines), 1 + (
                        len(solve.solution) if name == 'time' else len(rows)
                    ))

    def test_times(self) -> None:
        """A step ends at the date of its last move."""
        solve = sample('whole')
        rows = turned_rows(solve)
        text = '\n'.join(line.plain for line in draw_graphs(
            solve, NO_GRAPH._replace(time=True), THEMES[0], 160,
        ))
        moves = timed_moves(solve, rows)

        self.assertEqual(
            [round(move.time) for move in moves],
            [move.timed for move in solve.solution],
        )
        for row in rows:
            last = [move for move in moves if move.step == row.name][-1]
            self.assertIn(f'{ row.name } { last.time / 1000:.2f}', text)

    def test_rotations_removed(self) -> None:
        """The moves are those of the steps, rotations left out or not."""
        moves = "x@0 R@10 U@200 y@300 R'@500 U'@900"
        for disabled, count in ((False, 6), (True, 4)):
            solve = Solve(1, SECOND, "R U R' U'", moves=moves)
            solve.disable_rotations = disabled
            self.assertEqual(
                len(timed_moves(solve, turned_rows(solve))), count,
            )

    def test_single_move(self) -> None:
        """A solve of one move has its graphs, its fluency being unknown."""
        solve = Solve(1, SECOND, "R'", moves='R@0')
        drawings = self.draw_all(partial(draw_detail, solve, DetailView()))
        for text in drawings.values():
            for title in self.TITLES.values():
                self.assertIn(title, text)
            self.assertIn('Too few moves to measure a fluency.', text)
        self.assertNotRegex('\n'.join(plain_detail(solve, DetailView())), DRAWN)

    def test_methods(self) -> None:
        """Every method has its graphs, a skipped step being left out."""
        for name, method in (
                ('whole', 'lbl'), ('whole', 'raw'),
                ('cross with all the pairs', 'cf4op'),
                ('pairs together', 'cf4op'), ('short', 'cf4op'),
        ):
            solve = sample(name, method_name=method)
            with self.subTest(name, method=method):
                for width in (50, 160):
                    text = '\n'.join(line.plain for line in draw_graphs(
                        solve, GraphsView(), THEMES[0], width,
                    ))
                    for row in step_rows(solve):
                        if row.kind == 'skipped':
                            self.assertNotIn(row.name, text)

    def test_nothing(self) -> None:
        """Nothing is drawn when nothing is asked, or without the moves."""
        for solve, view in (
                (sample('whole'), NO_GRAPH),
                (Solve(1, SECOND, 'R'), GraphsView()),
        ):
            self.assertEqual(draw_graphs(solve, view, THEMES[0], 80), [])
            self.assertEqual(plain_graphs(solve, view), [])


class TestFindings(ScreenTestCase):
    """What a solve did well, and what to work on."""

    def test_every_word(self) -> None:
        """Nothing is lost at any width, in the file either."""
        solve = sample('whole')
        items = solve.diagnostic_items
        self.assertGreater(len(items), 3)
        expected = [
            ''.join(text.split())
            for item in items
            for text in (
                item['recommendation'], item['command'],
            )
        ]
        drawings = self.draw_all(partial(draw_diagnostics, items))
        for width, text in drawings.items():
            whole = ''.join(text.split())
            self.assertFalse(
                [part for part in expected if part not in whole], width,
            )
            for item in items:
                self.assertIn(f'{ item["impact_seconds"]:.2f}s', text)
        self.assertIn(items[0]['description'], drawings[160])

        lines = plain_diagnostics(items)
        self.assertEqual(len(lines), len(items) + 1)
        self.assertNotRegex('\n'.join(lines), DRAWN)
        for item in items:
            line = next(
                line for line in lines if item['description'] in line
            )
            for part in (
                    str(item['severity']), item['command'],
                    item['recommendation'],
                    f'{ item["impact_seconds"]:.2f}s',
            ):
                self.assertIn(part, line)

    def test_severities(self) -> None:
        """A severity is told by its squares and by its name."""
        item = sample('whole').diagnostic_items[0]
        for severity, squares in (
                (DiagnosticSeverity.CRITICAL, '■■■■ critical'),
                (DiagnosticSeverity.HIGH, '■■■□ high'),
                (DiagnosticSeverity.MEDIUM, '■■□□ medium'),
                (DiagnosticSeverity.LOW, '■□□□ low'),
        ):
            lines = draw_diagnostics(
                [{**item, 'severity': severity}], THEMES[0], 80,
            )
            self.assertTrue(lines[1].plain.startswith(squares))

    def test_nothing_found(self) -> None:
        """A sane solve is told, and has no empty frame."""
        solve = sample('whole')
        vars(solve).update(highlight_texts=[], diagnostic_items=[])
        for text in self.draw_all(
                partial(draw_detail, solve, DetailView(
                    cube=False, reconstruction=False, graphs=NO_GRAPH,
                )),
        ).values():
            self.assertNotIn('Highlights', text)
            self.assertIn('● No issue detected, sane solve!', text)
            self.assertNotIn('worst first', text)
        lines = plain_detail(solve, DetailView())
        self.assertEqual(lines[-1], 'No issue detected, sane solve!')

    def test_place(self) -> None:
        """The findings are under the card, side by side when it is large."""
        solve = sample('whole')
        for width, beside in ((BESIDE_WIDTH - 1, False), (BESIDE_WIDTH, True)):
            lines = [
                line.plain
                for line in draw_detail(solve, DetailView(), THEMES[0], width)
            ]
            praise, graphs, doctor = (
                next(
                    rank for rank, line in enumerate(lines)
                    if line.startswith(f'╭─ ● { title }')
                )
                for title in ('Highlights', 'Graphs', 'Diagnostics')
            )
            self.assertIs(praise < graphs, beside)
            self.assertLess(max(praise, graphs), doctor)
            # Both columns end together
            if beside:
                self.assertEqual(
                    lines[graphs - 1],
                    f'╰{ "─" * 64 }╯ ╰{ "─" * (width - 69) }╯',
                )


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
            color_system=None, highlighter=None,
        )
        with (
                patch('term_timer.interface.stats.SCREEN', Screen(console)),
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
                # Two solves are parted in a file
                self.assertIs('\n\n' in told, not width)

    def test_after_a_solve(self) -> None:
        """What is asked is shown, and nothing else, without the links."""
        solve = sample('whole')
        reporter = SolveReporter()
        vars(reporter).update(vars(Namespace(
            show_time_graph=False, show_tps_graph=False,
            show_fluency_graph=False, show_recognition_graph=False,
            show_highlights=False, show_doctor=False, free_play=False,
            counter=7,
        )))
        parts = {
            'show_reconstruction': ('Orientation', 'Orientation'),
            'show_time_graph': ('Time of each move', 'Elapsed'),
            'show_tps_graph': ('Turns per second', 'eTPS\n'),
            'show_fluency_graph': ('Fluency ─', 'Fluency\n'),
            'show_recognition_graph': ('Recognition and', 'Exec\n'),
            'show_highlights': ('Highlights ─', 'Highlight '),
            'show_doctor': ('Main diagnostic', 'Severity'),
        }
        for asked in (None, *parts):
            for name in parts:
                setattr(reporter, name, name == asked)
            for width, side in ((100, 0), (0, 1)):
                with (
                        self.subTest(asked, width=width),
                        self.solve_screens(width) as output,
                ):
                    reporter.analysis_line(solve)
                    text = output.getvalue()
                    self.assertIs('nalysis' in text, asked is not None)
                    for name, words in parts.items():
                        self.assertIs(words[side] in text, name == asked)
                    self.assertNotIn('cubedb.net', text)

        # The costliest one, alone
        reporter.show_doctor = True
        with self.solve_screens(100) as output:
            reporter.analysis_line(solve)
        self.assertEqual(len(re.findall(r'[■□]{4}', output.getvalue())), 1)

    def test_unknown_solve(self) -> None:
        """A solve that is not in the stack is told, and nothing drawn."""
        printer = SolveStatisticsReporter(3, [sample('whole')])
        with self.solve_screens(0) as output:
            printer.detail(2, 'cfop', 'DF', disable_rotations=False)
        self.assertIn('Invalid solve #2', output.getvalue())


if __name__ == '__main__':
    unittest.main()
