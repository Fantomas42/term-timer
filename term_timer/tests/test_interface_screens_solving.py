"""Tests for the screens of an attempt: scramble, inspection, time."""
import re
from functools import partial
from typing import Final

from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube
from rich.style import Style
from rich.text import Text

from term_timer.constants import SECOND
from term_timer.interface.design.theme import current_theme
from term_timer.interface.screens.running import Running
from term_timer.interface.screens.running import Step
from term_timer.interface.screens.running import draw_inspection
from term_timer.interface.screens.running import draw_running
from term_timer.interface.screens.running import plain_running
from term_timer.interface.screens.scramble import Applying
from term_timer.interface.screens.scramble import Picture
from term_timer.interface.screens.scramble import draw_applied
from term_timer.interface.screens.scramble import draw_applying
from term_timer.interface.screens.scramble import plain_applying
from term_timer.interface.screens.scramble import scrambling
from term_timer.tests.test_interface_screens import DRAWN
from term_timer.tests.test_interface_screens import ScreenTestCase

MOVES: Final = ('R', 'U', "F'", 'D2', 'B')


def picture(size: int = 3) -> Picture:
    """
    Scramble a cube.

    Returns:
        The cube.

    """
    state = VCube(size=size)
    state.rotate(' '.join(MOVES))

    return Picture(state, scrambling(parse_moves(' '.join(MOVES)), size), 'UF')


def style_of(lines: list[Text], part: str) -> Style:
    """
    Find how something is written.

    Returns:
        Its style, on the last line having it.

    """
    line = next(line for line in reversed(lines) if part in line.plain)
    index = line.plain.rindex(part)
    found = Style.null()
    for start, end, style in line.spans:
        if start <= index < end and isinstance(style, Style):
            found += style

    return found


class TestApplying(ScreenTestCase):
    """A scramble, while it is applied and after."""

    def test_states(self) -> None:
        """Every state keeps the scramble whole, at every width."""
        view = Applying(
            'Solve #1', MOVES * 5, 'z2', 'Apply it', picture(), followed=True,
            done=2, applied='[text]R[/text] [bold bad]✕ L[/bold bad]',
        )
        for state, wanted, missing in (
                (view, ('2/25', '✕ L', 'Apply it', 'scrambling'), ()),
                (
                    view._replace(complete=True, outcome='scrambled'),
                    ('ready to be solved!', ' scrambled '),
                    ('2/25', '✕', 'Apply it'),
                ),
                (
                    view._replace(outcome='skipped'), (' skipped ',),
                    ('Applied', 'Apply it'),
                ),
                (
                    view._replace(followed=False), ('Apply it',),
                    ('Applied', '/25'),
                ),
        ):
            drawings = self.draw_all(partial(draw_applying, state, None))
            for width, text in drawings.items():
                with self.subTest(outcome=state.outcome, width=width):
                    words = ' '.join(re.sub(r'[│╭╰╮╯─━]', ' ', text).split())
                    self.assertIn(f'z2 { " ".join(MOVES * 5) }', words)
                    for part in wanted:
                        self.assertIn(part.strip(), words)
                    for part in missing:
                        self.assertNotIn(part, words)

    def test_next_move(self) -> None:
        """What is done fades, the next move stands out, with a cube only."""
        theme = current_theme()
        view = Applying('Solve #1', MOVES, followed=True, done=2)
        lines = draw_applying(view, None, theme, 100)
        self.assertTrue(style_of(lines, "F'").underline)
        self.assertEqual(style_of(lines, 'R U').color, theme.style('dim').color)
        lines = draw_applying(
            view._replace(followed=False), None, theme, 100,
        )
        self.assertFalse(style_of(lines, "F'").underline)

    def test_room(self) -> None:
        """The cube leaves first, the frame being whole without it."""
        for size in (3, 5, 7):
            view = Applying('Solve #1', MOVES, picture=picture(size))
            theme = current_theme()
            whole = draw_applying(view, None, theme, 100)
            self.assertEqual(
                len(draw_applying(view, len(whole), theme, 100)), len(whole),
            )
            low = draw_applying(view, len(whole) - 1, theme, 100)
            self.assertEqual(len(low), 3)
            closed = view._replace(outcome='skipped')
            self.assertEqual(
                len(draw_applying(closed, 3, theme, 100)), len(whole),
            )

    def test_applied_alone(self) -> None:
        """Without a frame, the moves applied have a line of their own."""
        for complete, wanted in ((False, 'Applied     R'), (True, 'ready')):
            texts = self.draw_all(
                partial(draw_applied, '[text]R[/text]', complete=complete),
            )
            for text in texts.values():
                self.assertIn(wanted, text)

    def test_file(self) -> None:
        """The scramble is on one line, the cube face by face."""
        view = Applying('Solve #1', MOVES * 20, 'z2', picture=picture(5))
        lines = plain_applying(view)
        self.assertNotRegex('\n'.join(lines), DRAWN)
        self.assertEqual(lines[0], '# Solve #1')
        self.assertIn(f'z2 { " ".join(MOVES * 20) }', lines[1])
        self.assertEqual(len(lines), 3 + 1 + 5)
        self.assertEqual(
            len(plain_applying(view._replace(picture=None))), 2,
        )


class TestInspection(ScreenTestCase):
    """The countdown."""

    def test_colours(self) -> None:
        """The colour changes under three seconds, then under one."""
        theme = current_theme()
        for remaining, colour in (
                (15.0, 'accent'), (3.0, 'accent'), (2.99, 'caution'),
                (1.0, 'caution'), (0.99, 'bad'), (0.0, 'bad'),
        ):
            clock = f'{ remaining:05.2f}'
            lines = draw_inspection(remaining, 15, clock, theme, 80)
            self.assertEqual(
                style_of(lines, clock).color, theme.style(colour).color,
            )

    def test_bar(self) -> None:
        """The bar empties, a length of none being no error."""
        for remaining, length, full in ((15, 15, 1), (7.5, 15, 0.5), (0, 0, 0)):
            drawings = self.draw_all(
                partial(draw_inspection, remaining, length, '07.50'),
            )
            for text in drawings.values():
                bar = text.splitlines()[-1].strip('│ ')
                self.assertAlmostEqual(
                    bar.count('━') / len(bar), full, delta=0.05,
                )


class TestRunning(ScreenTestCase):
    """The time and the steps."""

    steps = (
        Step('Cross', 2 * SECOND, 2 * SECOND, 7),
        Step('F2L', 9 * SECOND, 7 * SECOND, 25),
        Step('PLL', 10 * SECOND, SECOND, 19),
    )

    def view(self, *ghosts: float, total: float | None = None) -> Running:
        """
        Make an attempt, raced or not.

        Returns:
            The attempt.

        """
        steps = tuple(
            step._replace(ghost=int(ghost * SECOND))
            for step, ghost in zip(self.steps, ghosts, strict=True)
        ) if ghosts else self.steps

        return Running(
            'Solve #1', 'Go [GO]:', 'timer_10', '00:10.123', steps, 6, '👻',
            None if total is None else int(total * SECOND),
        )

    def test_running(self) -> None:
        """The steps are there at every width, the time under them."""
        drawings = self.draw_all(partial(draw_running, self.view()))
        for width, text in drawings.items():
            with self.subTest(width):
                self.assertEqual(
                    text.splitlines()[-1].strip('│ '), 'Go [GO]: 00:10.123',
                )
                for part in ('00:02.000', '+7.00', '25 HTM', 'solving'):
                    self.assertIn(part, text)
                self.assertNotIn('+2.00', text)

    def test_no_motto(self) -> None:
        """The time is alone without a motto, and without steps."""
        view = self.view()._replace(motto='', steps=())
        lines = draw_running(view, current_theme(), 100)
        self.assertEqual(
            [line.plain for line in lines[1:]], ['│ 00:10.123'],
        )

    def test_colour(self) -> None:
        """The motto has the colour of the time it takes."""
        theme = current_theme()
        lines = draw_running(self.view(), theme, 100)
        self.assertEqual(
            style_of(lines, 'Go').color, theme.style('timer_10').color,
        )

    def test_bars(self) -> None:
        """The bars follow each other, up to the last step."""
        lines = draw_running(self.view(total=10), current_theme(), 100)[1:-1]
        bars = [
            (line.plain.index('━'), line.plain.rindex('━') + 1)
            for line in lines
        ]
        self.assertEqual(
            [end - start for start, end in bars], [8, 28, 4],
        )
        self.assertEqual(bars[0][1], bars[1][0])
        self.assertEqual(bars[1][1], bars[2][0])

    def test_outcomes(self) -> None:
        """The last step ends a solve, wins or loses a race."""
        for ghosts, total, word in (
                ((), 10, 'solved'), ((), 11, 'stopped'), ((), 0, 'given up'),
                ((1, 5, 11), 10, 'WIN'), ((1, 5, 10), 10, 'WIN'),
                ((1, 5, 9), 10, 'LOSS'), ((1, 5, 11), 12, 'stopped'),
        ):
            view = self.view(*ghosts, total=total)
            with self.subTest(word):
                for text in self.draw_all(
                        partial(draw_running, view),
                ).values():
                    self.assertIn(word, text.splitlines()[0])
                    self.assertNotIn('Go', text)
                self.assertIn(word, plain_running(view)[0])

    def test_ghost(self) -> None:
        """Each step tells how far the ghost is."""
        view = self.view(1, 9.5, 11, total=10)
        for text in self.draw_all(partial(draw_running, view)).values():
            self.assertRegex(text, r'👻\s+1\.00\s+▼\s+\+1\.00')
            self.assertRegex(text, r'👻\s+9\.50\s+▲\s+-0\.50')
        plain = plain_running(view)
        self.assertNotRegex('\n'.join(plain), DRAWN)
        self.assertEqual(plain[1].split()[-2:], ['Ghost', 'Gap'])
        self.assertEqual(plain[2].split()[-2:], ['1.00', '+1.00'])

    def test_first_steps(self) -> None:
        """A ghost knowing some of the steps only holds the others."""
        steps = (self.steps[0], self.steps[1]._replace(ghost=SECOND))
        view = self.view(total=9)._replace(steps=steps)
        self.draw_all(partial(draw_running, view))
        self.assertEqual(len(plain_running(view)), 4)

    def test_instant(self) -> None:
        """Steps done at once, as those of a solved cube, are drawn."""
        view = self.view()._replace(steps=(Step('Cross', 0, 0, 0),) * 7)
        for text in self.draw_all(partial(draw_running, view)).values():
            self.assertEqual(text.count('Cross'), 7)
