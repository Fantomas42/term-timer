"""Tests for the screen of an attempt that is over, and of its help."""
import unittest
from functools import partial
from typing import Final

from rich.cells import cell_len

from term_timer.constants import DNF
from term_timer.constants import PLUS_TWO
from term_timer.constants import SECOND
from term_timer.constants import SolveFlag
from term_timer.interface.design.bricks.text import HARD_SPACE
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.notice import remark
from term_timer.interface.screens.result import Figures
from term_timer.interface.screens.result import Projection
from term_timer.interface.screens.result import Record
from term_timer.interface.screens.result import Result
from term_timer.interface.screens.result import draw_commands
from term_timer.interface.screens.result import draw_result
from term_timer.interface.screens.result import plain_commands
from term_timer.interface.screens.result import plain_result
from term_timer.solve import Solve
from term_timer.tests.test_interface_screens import DRAWN
from term_timer.tests.test_interface_screens import ScreenTestCase

FIGURES: Final = Figures(
    [
        ('67 HTM', 'htm'), ('77 QTM', 'qtm'), ('2.86 TPS', 'tps'),
        ('2 missed QTM', 'exec-overhead'), ('11 pauses', 'caution'),
        ('Grade B', 'grade_b'),
    ],
    'Analysis', 'http://localhost:8333/3//7/',
)

FULL: Final = Result(
    'Solve #7', 27 * SECOND, delta=-6 * SECOND,
    averages=[('mo3', 32 * SECOND), ('ao5', 0), ('ao7', 3700 * SECOND)],
    records=[
        Record('single', 27 * SECOND, 30 * SECOND),
        Record('ao1000', 32 * SECOND, 33 * SECOND),
    ],
    projections=[
        Projection(5, 32 * SECOND, 0, 31 * SECOND),
        Projection(1000, None, 36 * SECOND, 'any'),
        Projection(12, 32 * SECOND, 36 * SECOND, None),
    ],
    figures=FIGURES,
)


def words(text: str) -> str:
    """
    Read a screen without its sides nor the places it folds at.

    Returns:
        Its words, a space apart.

    """
    return ' '.join(text.replace('│', ' ').split())


class TestResultScreen(ScreenTestCase):
    """What an attempt is worth."""

    def test_full(self) -> None:
        """Nothing is lost at any width, a value being never folded."""
        drawn = self.draw_all(partial(draw_result, FULL))
        for width, text in drawn.items():
            self.assertNotIn(HARD_SPACE, text)
            found = words(text)
            for part in (
                    'Solve #7', 'new PB', 'Duration 00:27.000 -6.00',
                    'Mo3 00:32.000', 'Ao5 DNF', 'Ao7 01:01:40.000',
                    'Record 🚀 New PB! 00:27.000 -3.00 was 00:30.000',
                    '🏆 Best Ao1000 00:32.000 -1.00 was 00:33.000',
                    *(measure for measure, _ in FIGURES.measures),
                    'Next Ao5 00:32.000 to DNF PB ≤ 00:31.000',
                    'Next Ao1000 — to 00:36.000 PB any',
                    'Next Ao12 00:32.000 to 00:36.000', 'Analysis ↗',
            ):
                self.assertIn(part, found, width)
        self.assertEqual(
            {cell_len(line) for line in drawn[100].splitlines()}, {100},
        )

    def test_states(self) -> None:
        """The frame tells what matters, in words and in its colour."""
        plain = FULL._replace(records=(), projections=(), averages=())
        theme = TerminalTheme('nuit', {})
        for result, state, colour, duration in (
                (plain, '', 'line', '00:27.000 -6.00'),
                (plain._replace(flag=DNF, delta=None), 'DNF', 'bad',
                 'DNF (00:27.000)'),
                (plain._replace(flag=PLUS_TWO), '+2', 'caution',
                 '00:29.000 = 00:27.000 +2 -6.00'),
                (plain._replace(records=FULL.records[1:]), 'best Ao1000',
                 'good', '00:27.000 -6.00'),
                (FULL, 'new PB', 'good', '00:27.000 -6.00'),
        ):
            with self.subTest(state):
                top, first, *_ = draw_result(result, theme, 100)
                self.assertIn(f'─ { state } ─╮' if state else '───╮', top.plain)
                self.assertIn(theme.style(colour), [
                    span.style for span in top.spans
                ])
                self.assertIn(f'Duration { duration }', words(first.plain))

    def test_race(self) -> None:
        """The time to beat, and who wins, penalty included."""
        theme = TerminalTheme('nuit', {})
        plain = FULL._replace(records=(), projections=(), averages=())
        cases: tuple[tuple[SolveFlag, int, str, str, str], ...] = (
            ('', 28, 'WIN', 'good', '00:28.000 WIN -1.00'),
            ('', 27, 'WIN', 'good', '00:27.000 WIN 0.00'),
            ('', 26, 'LOSS', 'bad', '00:26.000 LOSS +1.00'),
            ('+2', 28, 'LOSS', 'bad', '00:28.000 LOSS +1.00'),
            ('DNF', 28, 'DNF', 'bad', '00:28.000 LOSS'),
        )
        for flag, target, state, colour, ghost in cases:
            result = plain._replace(flag=flag, target=target * SECOND)
            with self.subTest(flag=flag, target=target):
                top = draw_result(result, theme, 100)[0]
                self.assertIn(f'─ { state } ─╮', top.plain)
                self.assertIn(theme.style(colour), [
                    span.style for span in top.spans
                ])
                for text in self.draw_all(
                        partial(draw_result, result),
                ).values():
                    self.assertIn(f'Ghost { ghost }', words(text))
                self.assertIn(f'Ghost { ghost }', [
                    ' '.join(line.split()) for line in plain_result(result)
                ])

    def test_first(self) -> None:
        """The first solve of a session, by hand, is a time alone."""
        lone = Result('Solve #1', 27 * SECOND)
        for text in self.draw_all(partial(draw_result, lone)).values():
            self.assertIn('Duration 00:27.000', words(text))
            for absent in ('Analysis', 'Record', 'Next', '↗'):
                self.assertNotIn(absent, text)
        self.assertEqual(
            plain_result(lone), ['# Solve #1, result', 'Duration  00:27.000'],
        )

    def test_plain(self) -> None:
        """In a file a value has its line, and the link its address."""
        lines = plain_result(FULL)
        self.assertNotRegex('\n'.join(lines), DRAWN)
        self.assertEqual([' '.join(line.split()) for line in lines], [
            '# Solve #7, result',
            'Duration 00:27.000',
            'Gap -6.00',
            'Mo3 00:32.000',
            'Ao5 DNF',
            'Ao7 01:01:40.000',
            'Record New PB! 00:27.000 -3.00 was 00:30.000',
            'Record Best Ao1000 00:32.000 -1.00 was 00:33.000',
            f'Analysis { ", ".join(text for text, _ in FIGURES.measures) }',
            'Next Ao5 00:32.000 to DNF, PB ≤ 00:31.000',
            'Next Ao1000 — to 00:36.000, PB any',
            'Next Ao12 00:32.000 to 00:36.000',
            'Analysis http://localhost:8333/3//7/',
        ])

    def test_figures(self) -> None:
        """A solve sums itself up, its moves being needed."""
        self.assertEqual(Solve(0, SECOND, 'R U').report_parts, [])
        solve = Solve(
            0, 1200 * 10 ** 6, 'R U', moves="U'@0 F@300 F'@600 R'@1200",
        )
        texts = [text for text, _ in solve.report_parts]
        for text in ('4 HTM', '3.33 TPS', '2 missed QTM'):
            self.assertIn(text, texts)
        self.assertRegex(texts[-1], '^Grade [A-FS]')
        theme = TerminalTheme('nuit', {})
        for text, name in solve.report_parts:
            self.assertIn(name, theme)
            self.assertIn(f'[{ name }]{ text }[/{ name }]', solve.report_line)


class TestCommandsScreen(ScreenTestCase):
    """The help of a decision."""

    TOKENS: Final = ('dnf', 'retry', 'save_quit', 'save')

    def test_widths(self) -> None:
        """Every command has its key, and its gesture on a cube."""
        for cubed in (False, True):
            drawn = self.draw_all(partial(
                draw_commands, 'Commands #7', self.TOKENS, cubed=cubed,
            ))
            for width, text in drawn.items():
                found = words(text)
                for part in (
                        'Commands #7', 'Set DNF & continue d',
                        'Save & quit q/Esc', 'Save & continue any key',
                ):
                    self.assertIn(part, found, width)
                for part in ('any key U R F L B', 'Cube', 'd —', 'undo each'):
                    self.assertIs(part in found, cubed, part)

    def test_plain(self) -> None:
        """A command is a row of a file."""
        self.assertEqual(
            plain_commands('Commands #7', ['dnf', 'save'], cubed=True), [
                '# Commands #7',
                'Command             Keyboard  Cube',
                'Set DNF & continue  d         -',
                'Save & continue     any key   U R F L B',
                'Cube commands are two moves that undo each other.',
            ],
        )


class TestRemark(ScreenTestCase):
    """A sentence with colours of its own."""

    def test_remark(self) -> None:
        """The light is left out of a file, as the colours are."""
        draw, plain = remark('good', 'Solve #7 saved  [bold text]9[/bold text]')
        for text in self.draw_all(draw).values():
            self.assertEqual(text, '● Solve #7 saved  9')
        self.assertEqual(plain(), ['Solve #7 saved 9'])


if __name__ == '__main__':
    unittest.main()
