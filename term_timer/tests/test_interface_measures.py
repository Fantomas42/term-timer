"""Tests for the bricks of the terminal drawing numbers."""
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import unittest
from collections.abc import Callable
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from datetime import timedelta
from functools import partial
from itertools import pairwise

from cubing_algs.vcube import VCube
from rich.style import Style
from rich.text import Text

from term_timer.interface.design.bricks.bar import Split
from term_timer.interface.design.bricks.bar import bar
from term_timer.interface.design.bricks.bar import progress
from term_timer.interface.design.bricks.bar import step_bar
from term_timer.interface.design.bricks.cube import CubeLook
from term_timer.interface.design.bricks.cube import cube
from term_timer.interface.design.bricks.curve import BRAILLE
from term_timer.interface.design.bricks.curve import Series
from term_timer.interface.design.bricks.curve import Values
from term_timer.interface.design.bricks.finding import SEVERITY_WIDTH
from term_timer.interface.design.bricks.finding import SQUARES
from term_timer.interface.design.bricks.finding import finding
from term_timer.interface.design.bricks.finding import finding_place
from term_timer.interface.design.bricks.finding import severity_tag
from term_timer.interface.design.bricks.frame import frame
from term_timer.interface.design.bricks.frame import inner
from term_timer.interface.design.bricks.gap import gap
from term_timer.interface.design.bricks.gap import gap_bar
from term_timer.interface.design.bricks.grid import grid
from term_timer.interface.design.bricks.scale import Band
from term_timer.interface.design.bricks.scale import scale
from term_timer.interface.design.bricks.solve_graph import Stretch
from term_timer.interface.design.bricks.solve_graph import solve_graph
from term_timer.interface.design.bricks.status import Status
from term_timer.interface.design.bricks.status import status
from term_timer.interface.design.bricks.text import spread
from term_timer.interface.design.bricks.trend_graph import trend_graph
from term_timer.interface.design.catalogue import BARS
from term_timer.interface.design.theme import TerminalTheme
from term_timer.tests.test_interface_bricks import LONG_NAME
from term_timer.tests.test_interface_bricks import THEME
from term_timer.tests.test_interface_bricks import WIDTHS
from term_timer.tests.test_interface_bricks import BrickTestCase
from term_timer.tests.test_interface_bricks import plain
from term_timer.tests.test_interface_bricks import style_of

SECOND = 1_000_000_000


def cells(line: Text) -> list[tuple[str, Style]]:
    """
    Read a line character by character.

    Returns:
        Each character with its style.

    """
    return [
        (
            char,
            Style.combine([Style(), *(
                span.style for span in line.spans
                if isinstance(span.style, Style)
                and span.start <= index < span.end
            )]),
        )
        for index, char in enumerate(line.plain)
    ]


def trend(  # ruff: ignore[too-many-parameters]
        values: Values,
        width: int = 80,
        *,
        rows: int = 18,
        digits: int = 1,
        mean: float | None = None,
        unit: str = '',
) -> list[Text]:
    """
    Draw the graph of a single series.

    Returns:
        The lines.

    """
    return trend_graph(
        THEME, [Series('Time', 'accent', values)], width,
        rows=rows, digits=digits, mean=mean, unit=unit,
    )


class TestSpread(BrickTestCase):
    """A text at the end of the line of another one."""

    @staticmethod
    def beside(right: str, content: str, width: int) -> list[Text]:
        """
        Put a text next to a content.

        Returns:
            The lines.

        """
        return spread(content, right, width, 2)

    def test_spread(self) -> None:
        """Nothing is lost at any width, whatever is on the right."""
        for right in ('', '0.31s', LONG_NAME):
            self.assert_whole(partial(self.beside, right))

        self.assertEqual(
            plain(spread('one two three', '1.0s', 14, 2)),
            ['one two   1.0s', '  three'],
        )

    def test_right_too_long(self) -> None:
        """What would take more than half of the room has its own line."""
        self.assertEqual(
            plain(spread('left', 'a long right text', 24)),
            ['left', 'a long right text'],
        )


class TestBar(BrickTestCase):
    """Shares, progresses and steps."""

    def test_bar(self) -> None:
        """A bar is as wide as asked, and is never empty for something."""
        for width in WIDTHS:
            for ratio in (-1, 0, 0.0001, 0.5, 1, 1.007, 40):
                self.assertEqual(
                    bar(THEME, ratio, width).cell_len, width,
                )

        self.assertEqual(bar(THEME, 0, 4).plain, '────')
        self.assertEqual(bar(THEME, 0.0001, 4).plain, '━───')
        self.assertEqual(bar(THEME, 0.5, 4, back=False).plain, '━━  ')
        self.assertEqual(bar(THEME, 1.007, 4).plain, '━━━━')

    def test_progress(self) -> None:
        """The count is always told, the bar when there is room."""
        for width in range(1, 161):
            line, = progress(THEME, 7, 19, max(width, 4))
            self.assertLessEqual(line.cell_len, max(width, 4))
            self.assertTrue(line.plain.endswith('7/19'))

        self.assertEqual(progress(THEME, 0, 0, 9)[0].plain, '───── 0/0')

    def test_step_bar(self) -> None:
        """Steps fill the width, and pairs are told together."""
        splits = [
            Split('Cross', 'step-cross', 0, 2 * SECOND),
            Split('F2L 1', 'step-f2l', SECOND, SECOND, 'F2L'),
            Split('F2L 2', 'step-f2l-even', SECOND, SECOND, 'F2L'),
            Split('OLL', 'step-oll', 0, 0),
            Split('PLL', 'step-pll', 2 * SECOND, 0),
        ]
        for width in WIDTHS:
            lines = step_bar(THEME, splits, width)
            self.assert_fits(lines, width)
            self.assertNotIn(' ', lines[0].plain)
            self.assertEqual(lines[0].cell_len, width)

        lines = step_bar(THEME, splits, 80)
        self.assertEqual(
            lines[0].plain,
            '━' * 20 + ('╌' * 10 + '━' * 10) * 2 + '╌' * 20,
        )
        legend = ' '.join(plain(lines[1:]))
        for text in ('Cross 2.00 25%', 'F2L 4.00 50%', 'OLL 0.00 0%',
                     '╌ recognition ━ execution'):
            self.assertIn(text, legend)

    def test_step_bar_without_time(self) -> None:
        """A solve without a time has no steps to draw."""
        self.assertEqual(step_bar(THEME, [], 80), [])
        self.assertEqual(
            step_bar(THEME, [Split('Cross', 'step-cross', 0, 0)], 80), [],
        )


class TestScale(BrickTestCase):
    """A value among its bands."""

    BANDS = (
        Band('Easy', 'easy', 0.5), Band('Good', 'good', 1),
        Band('Hard', 'hard', 1.5), Band('Again', 'again', 2),
    )

    def test_places(self) -> None:
        """A value is in its band, one out of the scale at its end."""
        for width in (30, 60, 100):
            size = min(width, 60)
            places = []
            for value in (-1, 0, 0.4, 0.7, 1.2, 1.7, 2, 9):
                lines = scale(THEME, value, self.BANDS, width)
                self.assert_fits(lines, width)
                names, line, limits = (text.plain for text in lines)
                self.assertEqual(names.split(), [
                    'Easy', 'Good', 'Hard', 'Again',
                ])
                self.assertEqual(limits.split(), ['0.5', '1', '1.5'])
                self.assertEqual(len(line), size)
                places.append(line.index('●'))
            self.assertEqual(places, sorted(places))
            self.assertEqual((places[0], places[-1]), (0, size - 1))


class TestGap(BrickTestCase):
    """The gap with a ghost."""

    def test_gap(self) -> None:
        """The sign tells the side without the colour, a tie being ahead."""
        for delta, text, name in (
                (-1_230_000_000, '▲ -1.23', 'good'),
                (0, '▲ 0.00', 'good'),
                (640_000_000, '▼ +0.64', 'bad'),
        ):
            line = gap(THEME, delta)
            self.assertEqual(line.plain, text)
            self.assertEqual(style_of(line, text), THEME.style(name))

    def test_gap_bar(self) -> None:
        """Ahead goes left, behind goes right, a tie nowhere."""
        for delta, text in (
                (-SECOND, '━━━━│    '), (SECOND, '    │━━━━'),
                (-1, '   ━│    '), (0, '    │    '),
                (9 * SECOND, '    │━━━━'),
        ):
            self.assertEqual(gap_bar(THEME, delta, SECOND, 9).plain, text)
        for width in range(1, 60):
            for delta in (-SECOND, 0, SECOND):
                self.assertEqual(
                    gap_bar(THEME, delta, 0, max(3, width)).cell_len,
                    max(3, width),
                )


class TestFinding(BrickTestCase):
    """What a diagnosis blames."""

    def test_finding(self) -> None:
        """The sentence, the cost and the advice are whole at any width."""
        self.assert_whole(lambda content, width: finding(
            THEME, 'high', content, '0.31s', [content], width,
        ))
        line = finding(THEME, 'low', 'One AUF', '0.02s', [], 50)[0]
        self.assertTrue(line.plain.startswith('■□□□ low      One AUF'))
        self.assertTrue(line.plain.endswith('0.02s'))
        self.assertEqual(line.cell_len, 50)

    def test_severity(self) -> None:
        """Each severity has its squares, and all are as wide."""
        self.assertEqual(len(set(SQUARES.values())), 4)
        for severity in SQUARES:
            tag = severity_tag(THEME, severity)
            self.assertEqual(tag.cell_len, SEVERITY_WIDTH)
            self.assertIn(severity, tag.plain)

    def test_place(self) -> None:
        """The command is next to the rule, or whole under it."""
        command = 'term-timer train -s pll -c "T"'
        self.assert_whole(lambda content, width: finding_place(
            THEME, content, '1.18s', width, content,
        ))
        for width in WIDTHS:
            lines = finding_place(THEME, 'PLL', '1.18s', width, command)
            self.assert_fits(lines, width)
            self.assertEqual(len(lines), 1)
            self.assertEqual(lines[0].cell_len, width)
            self.assertTrue(lines[0].plain.endswith(f'─ → { command }'))

        long = f'{ command } { command }'
        lines = finding_place(THEME, 'PLL', '1.18s', 72, long)
        self.assertEqual(lines[0].plain, 'PLL 1.18s ' + '─' * 62)
        self.assertEqual(lines[1].plain, f'  → { long }')
        self.assertEqual(
            plain(finding_place(THEME, 'Global', '4.94s', 20)),
            ['Global 4.94s ───────'],
        )


class TestGrid(BrickTestCase):
    """The attendance."""

    today = date(2027, 1, 14)

    def test_widths(self) -> None:
        """Every week is there as long as there is room."""
        for back in (0, 1, 6, 7, 40, 250, 900):
            days = {self.today - timedelta(days=back): 1}
            for width in WIDTHS:
                lines = grid(THEME, days, self.today, width)
                self.assert_fits(lines, width)
                self.assertGreaterEqual(len(lines), 9)

        # Eight months: two columns a week, then a single one
        days = {self.today - timedelta(days=250): 1}
        for width, size in ((80, 2), (60, 1)):
            text = ''.join(plain(grid(THEME, days, self.today, width)[1:8]))
            self.assertEqual(text.count('·') + text.count('█'), 251 * size)

    def test_levels(self) -> None:
        """The attempts of a day give its colour, from fixed floors."""
        monday = date(2026, 12, 21)
        for attempts, level in (
                (1, 1), (2, 2), (3, 2), (4, 3), (5, 3), (6, 4), (50, 4),
        ):
            line = grid(THEME, {monday: attempts}, monday, 80)[1]
            self.assertEqual(line.plain, 'Mon ██')
            self.assertEqual(
                style_of(line, '██'), THEME.style(f'punchcard-{ level }'),
            )

    def test_today(self) -> None:
        """Today is still open, yesterday is missed, tomorrow is blank."""
        monday = date(2026, 12, 21)
        lines = grid(THEME, {monday: 1}, monday + timedelta(days=2), 80)
        self.assertEqual(
            plain(lines[1:5]), ['Mon ██', 'Tue ··', 'Wed ··', 'Thu   '],
        )
        self.assertEqual(style_of(lines[2], '··'), THEME.style('dim'))
        self.assertEqual(style_of(lines[3], '··'), THEME.style('caution'))

    def test_months(self) -> None:
        """A month is told at its first week, across a change of year."""
        lines = grid(
            THEME, {date(2026, 11, 30): 1}, date(2027, 1, 14), 80,
        )
        self.assertEqual(lines[0].plain.rstrip(), '    N D       J')

    def test_recent_weeks_first(self) -> None:
        """When a year does not fit, the oldest weeks are left out."""
        days = {date(2024, 1, 1): 1, self.today: 6}
        lines = grid(THEME, days, self.today, 50)
        self.assertEqual(lines[4].plain[-1], '█')
        self.assertEqual(lines[4].cell_len, 50)

    def test_never_played(self) -> None:
        """Without a day there is nothing to draw."""
        self.assertEqual(grid(THEME, {}, self.today, 80), [])


class TestCube(BrickTestCase):
    """The drawing of cubing_algs, in lines."""

    look = CubeLook(palette='dracula', effect='face-visible', style='')

    @staticmethod
    def letters(lines: Sequence[Text]) -> str:
        """
        Read the facelets drawn.

        Returns:
            Their letters, sorted.

        """
        return ''.join(sorted(''.join(plain(list(lines))).replace(' ', '')))

    def assert_every_size(self, look: CubeLook) -> None:
        """Fail when a facelet is lost, in a frame or not."""
        for size in range(2, 8):
            state = VCube(size=size)
            state.rotate("R U F' L2 D")
            expected = ''.join(sorted(state.state))
            for width in range(50, 161, 3):
                lines = cube(state, width, orientation='DF', look=look)
                self.assert_fits(lines, width)
                self.assertEqual(self.letters(lines), expected)
                framed = frame(
                    THEME, 'Scramble',
                    cube(state, inner(width), look=look), width,
                )
                self.assert_fits(framed, width)

    def test_every_size_linear(self) -> None:
        """No facelet is lost in a line."""
        self.assert_every_size(self.look._replace(linear=True))

    def test_every_size_unfolded(self) -> None:
        """No facelet is lost unfolded."""
        self.assert_every_size(self.look._replace(linear=False))

    def test_layouts(self) -> None:
        """The layout is the one asked for, as long as there is room."""
        state = VCube()
        linear = CubeLook(linear=True)
        unfolded = CubeLook(linear=False)
        for width, look, count in (
                (59, linear, 3), (58, linear, 7), (50, linear, 7),
                (50, unfolded, 9),
        ):
            self.assertEqual(len(cube(state, width, look=look)), count)

        # Too wide unfolded, its faces are stacked, none being cut
        large = VCube(size=7)
        self.assertEqual(len(cube(large, 84, look=unfolded)), 21)
        self.assertEqual(len(cube(large, 83, look=unfolded)), 15)
        self.assertEqual(len(cube(large, 50, look=unfolded)), 23)

    def test_drawings_are_not_shared(self) -> None:
        """Changing the lines of a cube leaves the next one alone."""
        for linear in (True, False):
            look = CubeLook(linear=linear)
            first = cube(VCube(), 80, look=look)
            expected = [cells(line) for line in first]
            for line in first:
                line.append('x')
                line.stylize('bold')
            again = cube(VCube(), 80, look=look)
            self.assertEqual([cells(line) for line in again], expected)

    def test_mode(self) -> None:
        """A case keeps its layout, whatever the one of the user."""
        for linear in (True, False):
            lines = cube(
                VCube(), 50, mode='pll', look=CubeLook(linear=linear),
            )
            self.assertEqual(len(lines), 5)

    def test_note(self) -> None:
        """The note ends the last line, or goes under it."""
        look = CubeLook(linear=True)
        for width in WIDTHS:
            lines = cube(VCube(), width, note='93.75%', look=look)
            self.assert_fits(lines, width)
            self.assertTrue(lines[-1].plain.endswith(' 93.75%'))

        lines = cube(VCube(), 50, note=LONG_NAME, look=look)
        self.assertEqual(lines[-1].plain, LONG_NAME)


class TestStatus(BrickTestCase):
    """The status bar."""

    full = Status(
        kind='solve', name=LONG_NAME, count='12/50', routine='3/4',
        free_play=True, inspection=15, metronome=0.5, cube='GANi4_FB22',
        battery=87, gyroscope=True, daemon='outdated',
    )

    def text(self, state: Status, width: int, theme: TerminalTheme = THEME,
             ) -> str:
        """
        Draw the bar, which fills its width in a single line.

        Returns:
            Its text.

        """
        line, = status(theme, state, width)
        self.assertEqual(line.cell_len, width)

        return line.plain

    def assert_widths(self, theme: str) -> None:
        """Fail when a state is not exactly as wide as the screen."""
        opened = TerminalTheme(theme, {})
        for _, state in BARS:
            for width in range(4, 161):
                self.text(state, width, opened)

    def test_nuit(self) -> None:
        """Each state holds in a line, whatever its name is made of."""
        self.assert_widths('nuit')
        self.text(replace(self.full, name='漢字 [b]é\nx' * 9), 90)

    def test_dracula(self) -> None:
        """Each state holds in a line, in the second theme."""
        self.assert_widths('dracula')

    def test_papier(self) -> None:
        """Each state holds in a line, on a light background."""
        self.assert_widths('papier')

    def test_departures(self) -> None:
        """Texts are shortened, then items leave in their order."""
        shorter = (
            'Routine 3/4', LONG_NAME, 'FREE PLAY', 'outdated', 'GANi4',
        )
        ranks = (
            ('inspection 15s', '♩ 0.5s'), ('gyro',), ('3x3x3',), ('87%',),
            ('reprise-phase…',), ('● cube',), ('R 3/4', '12/50'),
            ('SOLVE', 'FREE', '▲ daemon'),
        )
        drawn = {
            width: self.text(self.full, width) for width in range(4, 201)
        }
        everything = drawn[200]
        for text in shorter:
            self.assertIn(text, everything)

        gone_at: list[int] = []
        for texts in (shorter, *ranks):
            # A short text is only looked for once texts are shortened
            widest = gone_at[0] if gone_at else 200
            widths = {
                max(
                    width for width in range(4, widest + 1)
                    if text not in drawn[width]
                )
                for text in texts
            }
            # Items of a same rank leave together
            self.assertEqual(len(widths), 1, texts)
            gone_at.append(widths.pop())

        for sooner, later in pairwise(gone_at):
            self.assertGreater(sooner, later)

    def test_alerts_stay(self) -> None:
        """A cube or a daemon lost and a low battery never leave."""
        for battery in (30, 15, 0):
            state = replace(self.full, battery=battery, daemon='gone')
            for width in range(26, 161):
                text = self.text(state, width)
                self.assertIn(f'▲ { battery }%', text)
                self.assertIn('✕ daemon', text)
        state = replace(self.full, cube_lost=True, daemon='gone')
        for width in range(26, 161):
            text = self.text(state, width)
            self.assertIn('✕ cube', text)
            self.assertIn('✕ daemon', text)
            self.assertNotIn('%', text)
            self.assertNotIn('gyro', text)

    def test_battery(self) -> None:
        """The battery is a tag from 30 % down, a bad one from 15 %."""
        for battery, name in (
                (31, None), (30, 'caution'), (16, 'caution'), (15, 'bad'),
        ):
            state = replace(self.full, battery=battery, name='default')
            line, = status(THEME, state, 200)
            text = f'{ battery }%'
            if name is None:
                self.assertNotIn(f'▲ { text }', line.plain)
                self.assertFalse(style_of(line, text).reverse)
            else:
                style = style_of(line, f'▲ { text }')
                self.assertTrue(style.reverse)
                self.assertEqual(style.color, THEME.label(name).color)

    def test_unknown(self) -> None:
        """What is not known is not told."""
        text = self.text(Status(kind='train', name='', size=''), 60)
        self.assertEqual(text.split(), ['TRAIN', '⌨', 'keyboard'])
        text = self.text(Status(kind='solve', name='x', cube='GAN'), 60)
        self.assertNotIn('%', text)

    def test_single_tag_at_rest(self) -> None:
        """At rest the kind of session is the only tag, even in a routine."""
        for theme in (THEME, TerminalTheme('papier', {})):
            for kind, name in (
                    ('solve', 'solve'), ('daily', 'daily'),
                    ('ghost', 'ghost'), ('train', 'trainer'),
                    ('drill', 'driller'),
            ):
                state = Status(
                    kind=kind,  # type: ignore[arg-type]
                    name='default', routine='1/2', count='1/5',
                    cube='GANi4_FB22', battery=87, gyroscope=True,
                )
                line, = status(theme, state, 140)
                tag = [
                    (char, style.color) for char, style in cells(line)
                    if style.reverse
                ]
                self.assertEqual(
                    ''.join(char for char, _ in tag), f' { kind.upper() } ',
                )
                self.assertEqual(
                    {colour for _, colour in tag}, {theme.label(name).color},
                )

    def test_filled(self) -> None:
        """The bar is painted from one side to the other."""
        for _, state in BARS:
            line, = status(THEME, state, 100)
            for _, style in cells(line):
                self.assertIsNotNone(style.bgcolor)

    def test_no_color(self) -> None:
        """Without colours, the tags are in reverse video."""
        code = (
            'from rich.console import Console\n'
            'from term_timer.interface.design.bricks.status import *\n'
            'from term_timer.interface.design.theme import TerminalTheme\n'
            'console = Console(force_terminal=True, highlighter=None)\n'
            'state = Status(kind="solve", name="x", free_play=True)\n'
            'line, = status(TerminalTheme("", {}), state, 60)\n'
            'console.print(line, soft_wrap=True)\n'
        )
        # In a process of its own: Rich keeps the codes of its first mode
        output = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, '-c', code],
            capture_output=True, check=True, text=True, encoding='utf-8',
            env={
                **os.environ, 'NO_COLOR': '1', 'TERM': 'xterm-256color',
                'PYTHONIOENCODING': 'utf-8',
            },
        ).stdout

        self.assertIn('\x1b[1;7m SOLVE \x1b[0m', output)
        self.assertIn('\x1b[1;7m FREE PLAY \x1b[0m', output)
        self.assertEqual(output.count('7m'), 2)
        self.assertNotIn('38;', output)
        self.assertNotIn('48;', output)


class TestGraphs(BrickTestCase):
    """The two graphs, and the curve they share."""

    cases: tuple[Values, ...] = (
        [31.2],
        [30.0, 30.0, 30.0],
        [30.0, None, 25.0, None],
        [None, 25.0, None],
        [0.0, 0.0],
        [30.0 + index % 7 for index in range(12)],
        [30.0 + index % 7 for index in range(13)],
        [None if index % 9 == 0 else 1000.0 + index for index in range(2500)],
    )

    @staticmethod
    def drawn(lines: Sequence[Text]) -> list[list[int]]:
        """
        Find the columns holding dots, line by line.

        Returns:
            The columns of each line.

        """
        return [
            [
                index for index, char in enumerate(line.plain)
                if BRAILLE < ord(char) <= BRAILLE + 0xff
            ]
            for line in lines
        ]

    def assert_fills(self, draw: Callable[[Values, int], list[Text]]) -> None:
        """Fail when a graph does not fill the width, or goes over it."""
        for values in self.cases:
            for width in range(30, 161):
                lines = draw(values, width)
                self.assert_fits(lines, width)
                self.assertEqual(max(line.cell_len for line in lines), width)
                self.assertTrue(any(self.drawn(lines)))

    def test_trend_widths(self) -> None:
        """The graph of a trend is as wide as asked."""
        self.assert_fills(
            lambda values, width: trend(values, width, mean=25.0, unit='s'),
        )

    def test_solve_widths(self) -> None:
        """The graph of a solve is as wide as asked."""
        steps = [Stretch(name, 'step', 1) for name in ('Cross', 'F2L 1')]
        self.assert_fills(lambda values, width: solve_graph(
            THEME, 'Time', [Series('Time', 'accent', values)], width,
            steps=steps, whole=25.0,
        ))

    def test_single_value(self) -> None:
        """A value alone is a level line, in the middle, told once."""
        lines = trend([31.24], 60, rows=5)
        rows = [row for row in self.drawn(lines) if row]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0], list(range(6, 60)))
        self.assertEqual(lines[2].plain[:6], '31.2 ┤'[:6])
        self.assertEqual(''.join(plain(lines)).count('31.2'), 1)
        self.assertEqual(lines[-1].plain.strip(), '1')

    def test_equal_values(self) -> None:
        """Equal values are a level line, whose scale has one number."""
        lines = trend([30.0] * 40, 60, rows=5, mean=30.0)
        self.assertEqual(len([row for row in self.drawn(lines) if row]), 1)
        self.assertEqual(
            sum('┤' in line.plain for line in lines), 1,
        )

    def test_dnf(self) -> None:
        """A DNF is a gap, a solve between two DNF being still drawn."""
        columns = sorted({
            column for row in self.drawn(
                trend([30.0, 31.0, None, 29.0, None, 28.0, 27.0], 66),
            ) for column in row
        })
        gaps = [
            (left, right) for left, right in pairwise(columns)
            if right > left + 1
        ]
        self.assertEqual(len(gaps), 2)
        self.assertEqual((columns[0], columns[-1]), (6, 65))
        # The scale is the one of the solves that count
        self.assertIn('27.0', ''.join(plain(trend([None, 27.0, 31.0]))))

    def test_nothing_to_draw(self) -> None:
        """Without a valid value there is no graph."""
        for values in ([], [None], [None, None]):
            self.assertEqual(trend(values), [])
            self.assertEqual(solve_graph(
                THEME, 'TPS', [Series('TPS', 'tps', values)], 80,
            ), [])

    def test_direction(self) -> None:
        """The highest is at the top, or the lowest when it is better."""
        for invert, top, bottom in ((False, '9.0', '1.0'),
                                    (True, '1.0', '9.0')):
            lines = solve_graph(
                THEME, 'Last solves', [Series('', 'accent', [1.0, 9.0])], 60,
                invert=invert,
            )
            self.assertTrue(lines[1].plain.strip().startswith(top))
            self.assertTrue(lines[-1].plain.strip().startswith(bottom))
            rows = self.drawn(lines[1:])
            self.assertEqual(rows[0][0] == 6, invert)

    def test_extent(self) -> None:
        """Values sharing a column show their extent, or their mean."""
        # Twenty values in each of the 108 columns of dots
        values = [float(index % 2 * 10) for index in range(2160)]
        wide = trend_graph(
            THEME, [Series('Time', 'dim', values, extent=True)], 60, rows=6,
        )
        mean = trend(values, 60, rows=6)
        self.assertTrue(all(self.drawn(wide)[:6]))
        self.assertEqual(len([row for row in self.drawn(mean) if row]), 1)

    def test_series(self) -> None:
        """The last series is on top, and a legend tells them apart."""
        level = [1.0, 2.0]
        lines = trend_graph(
            THEME,
            [Series('Time', 'dim', level, '2.00'), Series('Ao5', 'ao5', level)],
            60, rows=4,
        )
        self.assertEqual(lines[0].plain, '● Time 2.00   ● Ao5')
        self.assertEqual(style_of(lines[0], '● Ao5'), THEME.style('ao5'))
        lone = trend_graph(
            THEME, [Series('Time', 'dim', level, '2.00')], 60, rows=4,
            legend='last values',
        )
        self.assertEqual(lone[0].plain, '● Time 2.00   last values')
        dots = {
            style.color for line in lines[2:6] for char, style in cells(line)
            if ord(char) > BRAILLE
        }
        self.assertEqual(dots, {THEME.style('ao5').color})

    def test_numbers(self) -> None:
        """The first and last solves are numbered, no number touching."""
        for count in (1, 2, 5, 12, 13, 100, 1197, 25000):
            for width in WIDTHS:
                numbers = [
                    int(number) for number in
                    trend([1.0] * count, width, rows=1)[-1].plain.split()
                ]
                self.assertEqual(numbers[0], 1)
                self.assertEqual(numbers[-1], count)
                self.assertEqual(numbers, sorted(set(numbers)))

    def test_mean(self) -> None:
        """The mean is a rule behind the curve, told under it."""
        lines = trend([1.0, 3.0], 60, rows=5, digits=2, mean=2.0,
                           unit='TPS')
        self.assertIn('───', lines[2].plain)
        self.assertEqual(style_of(lines[2], '───'), THEME.style('caution'))
        self.assertEqual(lines[-1].plain.strip(), '─ mean 2.00 TPS')

    def test_whole_out_of_range(self) -> None:
        """A level no step reaches is on the scale, and at its level."""
        lines = plain(solve_graph(
            THEME, 'Fluency', [Series('Fluency', 'accent', [60.0, 80.0])], 60,
            digits=0, whole=40.0, unit='%',
        ))
        self.assertEqual(lines[1].split()[0], '80')
        self.assertEqual(lines[6].split()[0], '40')
        self.assertEqual(lines[7].split(), ['─', 'whole', 'solve', '40%'])

    def test_several_series(self) -> None:
        """Several series are named, the last one being on top."""
        lines = solve_graph(
            THEME, 'TPS',
            [Series('eTPS', 'tps-e', [4.0, 4.0]),
             Series('TPS', 'tps', [2.0, 4.0])], 60,
        )
        self.assertEqual(lines[1].plain, '● eTPS   ● TPS')

    def test_steps(self) -> None:
        """Names are under their steps, or listed when one does not fit."""
        steps = [
            Stretch('Cross', 'step-cross', 2), Stretch('F2L', 'step-f2l', 5),
            Stretch('OLL', 'step-oll', 0), Stretch('PLL', 'step-pll', 1),
        ]
        shown = [step for step in steps if step.size]
        series = [Series('TPS', 'tps', [1.0, 2.0])]
        lines = solve_graph(THEME, 'TPS', series, 86, steps=shown)
        axis, names = plain(lines[-2:])
        self.assertEqual(axis.count('┬'), 2)
        for name in ('F2L', 'PLL'):
            self.assertEqual(axis[names.index(name)], '┬')
        self.assertEqual(names.index('Cross'), 6)

        for width in WIDTHS:
            lines = solve_graph(THEME, 'TPS', series, width, steps=steps)
            self.assertEqual(
                lines[-1].plain.split(), ['Cross', 'F2L', 'OLL', 'PLL'],
            )


if __name__ == '__main__':
    unittest.main()
