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
            done=2, applied='[text]R[/text] [bold bad]L[/bold bad]',
        )
        for state, wanted, missing in (
                (view, ('2/25', 'z2 R L', 'Apply it', 'scrambling'), ()),
                (
                    view._replace(complete=True, outcome='scrambled'),
                    ('ready to be solved!', ' scrambled '),
                    ('2/25', 'z2 R L', 'Apply it'),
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

    def test_target(self) -> None:
        """The time to beat is in the title, but of a scramble left aside."""
        view = Applying(
            'Daily 2026-12-21 attempt #2', MOVES, 'z2', target=33 * SECOND,
        )
        for outcome, complete, shown in (
                (None, False, True), ('scrambled', True, True),
                ('', False, True), ('skipped', False, False),
        ):
            drawings = self.draw_all(partial(
                draw_applying,
                view._replace(outcome=outcome, complete=complete), None,
            ))
            for width, text in drawings.items():
                with self.subTest(outcome=outcome, width=width):
                    self.assertIs('to beat 00:33.000' in text, shown)
                    self.assertIs('skipped' in text, not shown)
        self.assertEqual(
            plain_applying(view)[0],
            '# Daily 2026-12-21 attempt #2, to beat 00:33.000',
        )

    def test_measured(self) -> None:
        """The time and the speed are told once the cube is scrambled."""
        view = Applying(
            'Daily 2026-12-21 attempt #2', MOVES, followed=True,
            complete=True, outcome='scrambled',
            time=12_340_000_000, tps=2.414,
        )
        figures = 'scrambled · 00:12.340 · 2.41 TPS'
        for width, text in self.draw_all(
                partial(draw_applying, view, None),
        ).items():
            with self.subTest(width=width):
                self.assertIn(
                    figures, ' '.join(re.sub(r'[│─]', ' ', text).split()),
                )

        # Next to the time to beat, which is alone when they do not hold
        raced = view._replace(target=33 * SECOND)
        for width, expected in (
                (100, f' to beat 00:33.000 · { figures } '),
                (60, ' to beat 00:33.000 '),
        ):
            with self.subTest(raced=width):
                lines = draw_applying(raced, None, current_theme(), width)
                self.assertIn(expected, lines[0].plain.replace('\xa0', ' '))
                self.assertIs(
                    'TPS' in ''.join(line.plain for line in lines),
                    figures in expected,
                )

        # The last width they hold in, and the one under it
        shown = [
            'TPS' in draw_applying(
                raced, None, current_theme(), width,
            )[0].plain for width in range(60, 101)
        ]
        self.assertEqual(shown, sorted(shown))
        for width in range(60, 101):
            lines = draw_applying(raced, None, current_theme(), width)
            self.assertIn('to beat', lines[0].plain)

    def test_not_measured(self) -> None:
        """Nothing is told of a scramble left aside, or done by hand."""
        view = Applying('Solve #1', MOVES, outcome='scrambled', complete=True)
        for state in (view, view._replace(
                followed=True, complete=False, outcome='skipped',
                time=SECOND, tps=1,
        )):
            with self.subTest(outcome=state.outcome):
                line = draw_applying(state, None, current_theme(), 100)[0]
                self.assertNotIn('TPS', line.plain)
                self.assertIn(f' { state.outcome } ', line.plain)

    def test_held_wrong(self) -> None:
        """The rotation takes the place of the advice, on as many lines."""
        view = Applying(
            'Solve #1', MOVES, 'z2', 'Apply the scramble', picture(),
            followed=True, applied='[bold bad]B[/bold bad]',
        )
        wrong = view._replace(correction="y'")
        former = self.draw_all(partial(draw_applying, view, None))
        for width, text in self.draw_all(
                partial(draw_applying, wrong, None),
        ).items():
            with self.subTest(width=width):
                self.assertIn(
                    "Cube held wrong? Undo, then turn it: y'", text,
                )
                self.assertNotIn('Apply the scramble', text)
                self.assertEqual(
                    len(text.splitlines()), len(former[width].splitlines()),
                )
        theme = current_theme()
        style = style_of(draw_applying(wrong, None, theme, 100), "y'")
        self.assertEqual(style.color, theme.style('caution').color)
        self.assertTrue(style.bold)

    def test_next_move(self) -> None:
        """What is done fades, the next move stands out, with a cube only."""
        theme = current_theme()
        view = Applying('Solve #1', MOVES, followed=True, done=2)
        lines = draw_applying(view, None, theme, 100)
        self.assertTrue(style_of(lines, "F'").underline)
        self.assertEqual(
            style_of(lines, "F'").color, theme.style('next-move').color,
        )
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

    def test_large_cube(self) -> None:
        """A cube whose faces need the room is not made compact."""
        theme = current_theme()
        for size, widest in ((3, 100), (5, 100), (6, 160), (7, 160)):
            for outcome in (None, 'scrambled'):
                view = Applying(
                    'Solve #1', MOVES, picture=picture(size), outcome=outcome,
                )
                with self.subTest(size=size, outcome=outcome):
                    self.assertEqual(
                        draw_applying(view, None, theme, 160),
                        draw_applying(view, None, theme, widest),
                    )
                    if outcome:
                        self.assertEqual(
                            draw_applying(view, None, theme, 160)[0].cell_len,
                            widest,
                        )

    def test_applied_alone(self) -> None:
        """Without a frame, the moves applied have a line of their own."""
        for complete, wanted in ((False, 'Applied     R'), (True, 'ready')):
            texts = self.draw_all(
                partial(draw_applied, '[text]R[/text]', complete=complete),
            )
            for text in texts.values():
                self.assertIn(wanted, text)
        for text in self.draw_all(
                partial(draw_applied, '[text]R[/text]', rotation='z2'),
        ).values():
            self.assertIn('Applied     z2 R', text)

    def test_applied_under_scramble(self) -> None:
        """A move applied is right under the one asked, rotation included."""
        moves = MOVES * 5
        theme = current_theme()
        for rotation in ('', 'z2', "x y'"):
            view = Applying(
                'Solve #1', moves, rotation, followed=True, done=len(moves),
                applied=' '.join(f'[text]{ move }[/text]' for move in moves),
            )
            for width in (50, 60, 100, 140):
                with self.subTest(rotation=rotation, width=width):
                    text = '\n'.join(
                        line.plain.rstrip(' │')
                        for line in draw_applying(view, None, theme, width)
                    )
                    asked, applied = text.split('Scramble')[1].split('Applied')
                    self.assertEqual(
                        applied.partition('━')[0].split('\n')[:-1],
                        [
                            line if index else f' { line }'
                            for index, line in enumerate(
                                asked.split('\n')[:-1],
                            )
                        ],
                    )

    def test_rotation_colours(self) -> None:
        """No cube tells the rotation: applied, it has colours of its own."""
        theme = current_theme()
        view = Applying('Solve #1', MOVES, "x y' z2", followed=True)
        lines = draw_applying(view, None, theme, 100)
        asked = [line for line in lines if 'Scramble' in line.plain]
        applied = [line for line in lines if 'Applied' in line.plain]
        for move in ('x', "y'", 'z2'):
            with self.subTest(move=move):
                self.assertEqual(
                    style_of(asked, move).color, theme.style('rotation').color,
                )
                self.assertEqual(
                    style_of(applied, move).color,
                    theme.style(f'rotation_{ move[0] }').color,
                )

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

    def view(
            self, *ghosts: float, total: float | None = None,
            target: float | None = None,
    ) -> Running:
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
            'Solve #1', 'Go [GO]:', 'timer_10', '00:10.123', steps, 6,
            None if target is None else int(target * SECOND),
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
        for ghosts, target, total, word in (
                ((), None, 10, 'solved'), ((), None, 11, 'stopped'),
                ((), None, 0, 'given up'),
                ((1, 5, 11), 11, 10, 'WIN by 1.00'),
                ((1, 5, 10), 10, 10, 'WIN tie'),
                ((1, 5, 9), 9, 10, 'LOSS by 1.00'),
                ((1, 5, 11), 11, 12, 'stopped'),
                ((1, 5, 11), 11, 0, 'given up'),
                # Two seconds of penalty, and a ghost without its steps
                ((1, 5, 9), 11, 10, 'WIN by 1.00'),
                ((), 9.5, 10, 'LOSS by 0.50'),
        ):
            view = self.view(*ghosts, total=total, target=target)
            with self.subTest(word):
                for text in self.draw_all(
                        partial(draw_running, view),
                ).values():
                    self.assertIn(word, text.splitlines()[0])
                    self.assertNotIn('Go', text)
                self.assertIn(word, plain_running(view)[0])

    def test_ghost(self) -> None:
        """Each step tells how far the ghost is."""
        view = self.view(1, 9.5, 11, total=10, target=11)
        for text in self.draw_all(partial(draw_running, view)).values():
            words = ' '.join(re.sub(r'[│━]', ' ', text).split())
            for part in ('ghost 1.00 ▼ +1.00', 'ghost 9.50 ▲ -0.50'):
                self.assertIn(part, words)
        plain = plain_running(view)
        self.assertEqual(
            plain[0], '# Solve #1, WIN by 1.00, to beat 00:11.000',
        )
        self.assertNotRegex('\n'.join(plain), DRAWN)
        self.assertEqual(plain[1].split()[-2:], ['Ghost', 'Gap'])
        self.assertEqual(plain[2].split()[-2:], ['1.00', '+1.00'])

    def test_gap_bars(self) -> None:
        """Ahead is on the left of the axis, behind on its right."""
        view = self.view(1, 9.5, 10, total=10, target=10)
        lines = draw_running(view, current_theme(), 120)[1:4]
        bars = [line.plain[1:-1].partition('│') for line in lines]
        self.assertEqual(
            [(left.count('━'), right.count('━')) for left, _, right in bars],
            [(0, 14), (7, 0), (0, 0)],
        )
        self.assertEqual(len({len(left) for left, *_ in bars}), 1)

    def test_target(self) -> None:
        """The time to beat is in the title, the lead next to the time."""
        for ghosts, lead in (
                ((1, 5, 11), 'ahead by 1.00'), ((1, 5, 10), 'ahead by 0.00'),
                ((1, 5, 9.5), 'behind by 0.50'), ((), ''),
        ):
            view = self.view(*ghosts, target=11)
            for text in self.draw_all(partial(draw_running, view)).values():
                top, *_, last = text.splitlines()
                self.assertIn('to beat 00:11.000', top)
                self.assertNotIn('solving', top)
                self.assertEqual(
                    last.strip('│ '), f'Go [GO]: 00:10.123  { lead }'.strip(),
                )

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

    def test_no_room_for_the_bars(self) -> None:
        """The bars leave when they would be too short to tell anything."""
        view = self.view()
        for width, barred in ((100, True), (40, False)):
            with self.subTest(width=width):
                text = '\n'.join(
                    line.plain
                    for line in draw_running(view, current_theme(), width)
                )
                self.assertIn('25 HTM', text)
                self.assertEqual('━' in text, barred)
