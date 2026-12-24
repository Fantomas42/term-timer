"""Tests for the screens of a drill."""
import re
import unittest
from functools import partial
from typing import Final

from rich.text import Text

from term_timer.constants import SECOND
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.design.theme import current_theme
from term_timer.interface.screens.drill import Drill
from term_timer.interface.screens.drill import Rep
from term_timer.interface.screens.drill import draw_drill
from term_timer.interface.screens.drill import draw_drill_summary
from term_timer.interface.screens.drill import draw_rep
from term_timer.interface.screens.drill import draw_rep_titles
from term_timer.interface.screens.drill import plain_drill
from term_timer.interface.screens.drill import plain_drill_summary
from term_timer.interface.screens.drill import plain_rep
from term_timer.interface.screens.drill import plain_rep_titles
from term_timer.interface.screens.drill import spell_delta
from term_timer.stats import DrillStatistics
from term_timer.tests.test_interface_screens import DRAWN
from term_timer.tests.test_interface_screens import ScreenTestCase
from term_timer.tests.test_interface_screens_result import words

SEXY: Final = "R U R' U'"

INSTRUCTION: Final = 'Execute the algorithm on the cube to time the rep'


class TestDrillScreen(ScreenTestCase):
    """What is drilled."""

    def test_limits(self) -> None:
        """The algorithm is told whole, with its limits."""
        for view, reps, limit in (
                (Drill(SEXY, 4, 12, 90, cubed=True), '12', '1:30'),
                (Drill(SEXY, 4, duration=45), 'no limit', '45s'),
                (Drill(' '.join([SEXY] * 12), 48), 'no limit', 'none'),
        ):
            with self.subTest(view):
                for text in self.draw_all(partial(draw_drill, view)).values():
                    # Without the rule a long algorithm goes across
                    found = words(re.sub(r'[─╭╮]', '', text))
                    for part in (
                            view.algorithm, f'{ view.htm } HTM',
                            f'Reps { reps }', f'Time limit { limit }',
                    ):
                        self.assertIn(part, found)
                    self.assertEqual(INSTRUCTION in found, view.cubed)
                self.assertEqual(plain_drill(view), [
                    f'# drill, { view.algorithm }, { view.htm } HTM',
                    f'Reps        { reps }', f'Time limit  { limit }',
                ])


class TestRepScreen(ScreenTestCase):
    """The reps, one after the other."""

    def test_columns(self) -> None:
        """The columns hold still, whatever the rank and the time."""
        reps = [
            Rep(1, SECOND, 4, 100, None, SECOND),
            Rep(120, 75 * SECOND, .05, 61, 74 * SECOND, SECOND),
            Rep(1000, 600 * SECOND, 12.5, 0, -SECOND, SECOND),
        ]

        def draw(theme: TerminalTheme, width: int) -> list[Text]:
            return [
                *draw_rep_titles(theme, width),
                *(
                    line for rep in reps
                    for line in draw_rep(rep, theme, width)
                ),
            ]

        for text in self.draw_all(draw).values():
            lines = text.split('\n')
            self.assertEqual(len(lines), 4)
            for title, *values in (
                    ('Rep', '#001', '#120', '#1000'),
                    ('Time', '00:01.000', '01:15.000', '10:00.000'),
                    ('Delta', '—', '+74.00', '-1.00'),
                    ('TPS', '4.00', '0.05', '12.50'),
                    ('Fluency', '100%', '61%', '—'),
            ):
                end = lines[0].index(title) + len(title)
                for line, value in zip(lines[1:], values, strict=True):
                    self.assertTrue(line[:end].endswith(f' { value }') or (
                        line[:end].endswith(value) and title == 'Rep'
                    ), line)

    def test_very_long(self) -> None:
        """A value wider than its column pushes the others, uncut."""
        view = Rep(12_345, 4000 * SECOND, .01, 100, -4000 * SECOND, SECOND)
        for text in self.draw_all(partial(draw_rep, view)).values():
            self.assertIn('#12345  01:06:40.000  -4000.00   0.01', text)

    def test_bar(self) -> None:
        """The bars share the scale of the first rep."""
        sizes = [
            draw_rep(
                Rep(2, int(time * SECOND), 4, first=SECOND),
                current_theme(), 100,
            )[0].plain.count('━')
            for time in (.5, 1, 1.5, 60)
        ]
        self.assertEqual(sizes, [10, 20, 30, 30])

    def test_delta(self) -> None:
        """A sign tells what the colour does, nothing being neither."""
        for delta, told in (
                (None, ('', 'dim')), (0, ('0.00', 'dim')),
                (-1_000_000, ('0.00', 'dim')), (1_000_000, ('0.00', 'dim')),
                (SECOND, ('+1.00', 'bad')), (-SECOND, ('-1.00', 'good')),
        ):
            with self.subTest(delta):
                self.assertEqual(spell_delta(delta), told)

    def test_plain(self) -> None:
        """Every column is in a file, and nothing drawn."""
        lines = [
            *plain_rep_titles(), *plain_rep(Rep(1, SECOND, 4)),
            *plain_rep(Rep(2, 2 * SECOND, 2, 90, SECOND, SECOND)),
        ]
        self.assertEqual(lines, [
            '  Rep       Time    Delta    TPS  Fluency',
            ' #001  00:01.000        -   4.00        -',
            ' #002  00:02.000    +1.00   2.00      90%',
        ])


class TestSummaryScreen(ScreenTestCase):
    """What the reps were worth."""

    def test_full(self) -> None:
        """The figures and both graphs are at every width."""
        stats = DrillStatistics(
            [2 * SECOND, SECOND, 3 * SECOND], [4.0, 8.0, 2.0], [80, 60, 70],
            qtm=8,
        )
        for width, text in self.draw_all(
                partial(draw_drill_summary, stats, SEXY),
        ).items():
            found = words(text)
            for part in (
                    f'Drill summary { SEXY }', 'Reps 3', 'Moves 24',
                    'Time 00:06.000', 'Mean 00:02.000 4.67 70%',
                    'Best 00:01.000 8.00 80%', 'Worst 00:03.000 2.00 60%',
                    'Rep times', 'mean 2.00 s', 'Turns per second',
                    'mean 4.67 TPS',
            ):
                self.assertIn(part, found, width)
            aside = any(
                'Rep times' in line and 'Turns per second' in line
                for line in text.split('\n')
            )
            self.assertEqual(aside, width >= 94)

        self.assertEqual(plain_drill_summary(stats, SEXY), [
            f'# drill, { SEXY }, summary',
            'Reps   3', 'Moves  24', 'Time   00:06.000', '',
            'Rep         Time   TPS  Fluency',
            'Mean   00:02.000  4.67      70%',
            'Best   00:01.000  8.00      80%',
            'Worst  00:03.000  2.00      60%',
        ])

    def test_by_hand(self) -> None:
        """Many reps nothing measured: no fluency on a screen, nor moves."""
        stats = DrillStatistics(
            [SECOND + rank * 1_000_000 for rank in range(150)],
            [4.0] * 150, [0] * 150,
        )
        for text in self.draw_all(
                partial(draw_drill_summary, stats, SEXY),
        ).values():
            self.assertIn('150', words(text).split('Turns per second')[1])
            for word in ('Fluency', 'Moves', '%'):
                self.assertNotIn(word, text)

        plain = plain_drill_summary(stats, SEXY)
        self.assertNotRegex('\n'.join(plain), DRAWN)
        self.assertRegex(plain[-1], r'^Worst .* 4\.00 +-$')


if __name__ == '__main__':
    unittest.main()
