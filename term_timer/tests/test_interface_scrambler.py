"""Tests for the scramble living on the screen while it is applied."""
import unittest
from collections.abc import Generator
from contextlib import contextmanager
from io import StringIO
from unittest.mock import Mock
from unittest.mock import patch

from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube

from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import current_theme
from term_timer.interface.scrambler import Scrambler
from term_timer.tests.test_interface_design_session import Window
from term_timer.tests.test_interface_design_session import footer

MOVES = "R U F' D2 B"


class LoneScrambler(Scrambler):
    """What a scramble needs, and nothing more."""

    show_cube = True
    bluetooth_interface = None
    orientation_faces = 'UF'
    cube_orientation_moves = parse_moves('')
    inspection_length = 0
    target = None

    def __init__(self, moves: str = MOVES, size: int = 3) -> None:
        """
        Prepare the first scramble.

        Args:
            moves: The scramble.
            size: The size of the cube.

        """
        super().__init__()
        self.counter = 1
        self.scramble = self.scramble_oriented = parse_moves(moves)
        self.cube = VCube(size=size)
        self.cube.rotate(moves)

    def start(self, *, cubed: bool = False) -> None:
        """
        Show the scramble.

        Args:
            cubed: Whether a cube follows it.

        """
        self.bluetooth_interface = Mock() if cubed else None
        self.start_line(self.cube)


@contextmanager
def pinned(window: Window) -> Generator[None]:
    """
    Hold a window, as a session does.

    Yields:
        Nothing.

    """
    with (
            patch(
                'term_timer.interface.design.screen.os.get_terminal_size',
                window.size,
            ),
            patch('sys.stdout', window), patch('sys.stderr', window),
            SCREEN.session(footer),
    ):
        yield


class TestScrambler(unittest.TestCase):
    """The scramble stays on the screen until it is applied."""

    def titles(self, window: Window) -> list[str]:
        """
        Read the frames on the screen, the history included.

        Returns:
            The last word of each title, its rule left out.

        """
        found = []
        for line in window.lines:
            self.assertNotIn('…', line)
            if '●' in line:
                found.append(line.strip(' ─╮').split()[-1])

        return found

    def test_applied(self) -> None:
        """A single frame moves on, then closes for good."""
        window, scrambler = Window(columns=100), LoneScrambler()
        with pinned(window):
            scrambler.start(cubed=True)
            self.assertEqual(self.titles(window), ['scrambling'])
            self.assertIn('0/5', ' '.join(window.lines))
            scrambler.print_scramble_frame('[text]R[/text]', is_complete=False)
            self.assertIn('│ Applied     R', window.lines)
            scrambler.print_scramble_frame('', is_complete=True)
            self.assertIsNone(scrambler.applying)
            self.assertEqual(self.titles(window), ['scrambled'])
            # The rest of the session leaves it alone
            scrambler.close_scramble('skipped')
            scrambler.scramble_done()
        self.assertEqual(self.titles(window), ['scrambled'])
        self.assertIn('ready to be solved', ' '.join(window.lines))

    def test_by_hand(self) -> None:
        """The word of the solver is enough, never with a cube."""
        for cubed, state in ((False, 'scrambled'), (True, 'scrambling')):
            window, scrambler = Window(columns=100), LoneScrambler()
            with self.subTest(cubed=cubed), pinned(window):
                scrambler.start(cubed=cubed)
                scrambler.scramble_done()
                self.assertEqual(self.titles(window), [state])
                self.assertNotIn('ready', ' '.join(window.lines))

    def test_shown_again(self) -> None:
        """The same scramble takes its own place, another one is below."""
        window, scrambler = Window(columns=100), LoneScrambler()
        with pinned(window):
            scrambler.start()
            scrambler.drop_scramble(MOVES, 1)
            scrambler.start()
            self.assertEqual(self.titles(window), ['scrambling'])
            scrambler.drop_scramble(MOVES, 2)
            scrambler.close_scramble('skipped')
            scrambler.start()
            self.assertEqual(self.titles(window), ['skipped', 'scrambling'])

    def test_low_window(self) -> None:
        """The cube is above when it does not hold, and in the end."""
        window, scrambler = Window(rows=10, columns=100), LoneScrambler()
        with pinned(window):
            scrambler.start(cubed=True)
            lines = window.lines
            self.assertLess(
                next(i for i, line in enumerate(lines) if '100%' in line),
                next(i for i, line in enumerate(lines) if '●' in line),
            )
            for _ in range(8):
                scrambler.print_scramble_frame('R', is_complete=False)
            self.assertEqual(self.titles(window), ['scrambling'])
            scrambler.print_scramble_frame('', is_complete=True)
        self.assertEqual(
            sum('100%' in line for line in window.lines), 1,
        )

    def test_narrower_and_lower(self) -> None:
        """Whatever becomes of the window, the scramble is on it, whole."""
        long = parse_moves(' '.join([MOVES] * 4))
        window = Window(rows=24, columns=100)
        scrambler = LoneScrambler(str(long))
        with pinned(window):
            scrambler.start(cubed=True)
            for rows, columns in (
                    (24, 50), (14, 50), (10, 50), (24, 100), (9, 70),
            ):
                with self.subTest(rows=rows, columns=columns):
                    window.emulator.resize(rows, columns)
                    window.answer(SCREEN)
                    visible = '\n'.join(window.emulator.visible)
                    self.assertIn('scrambling', visible)
                    self.assertIn('Apply the scramble', visible)
                    words = visible[visible.rindex('Scramble  '):].split()
                    self.assertEqual(
                        sum(words.count(move) for move in {*MOVES.split()}),
                        20,
                    )

    def test_advice(self) -> None:
        """What to do depends on the cube, and on the inspection."""
        scrambler = LoneScrambler()
        found = []
        for scrambler.bluetooth_interface in (None, Mock()):
            for scrambler.inspection_length in (0, 15):
                found.append(scrambler.advice)
        self.assertEqual(found, [
            'Press any key once scrambled to start the timer',
            'Press any key once scrambled to start the inspection',
            'Apply the scramble to init the timer',
            'Apply the scramble to start the inspection',
        ])

    def test_big_cube(self) -> None:
        """A 5x5x5 higher than the window hides nothing of its scramble."""
        window = Window(rows=16, columns=100)
        scrambler = LoneScrambler("2R Uw 3Fw2 D L'", 5)
        with pinned(window):
            scrambler.start()
            self.assertIn(
                "│ Scramble    2R Uw 3Fw2 D L'", window.emulator.visible,
            )

    def test_redirected(self) -> None:
        """A file gets the scramble once, and nothing of its progress."""
        output, scrambler = StringIO(), LoneScrambler()
        with patch('sys.stdout', output):
            scrambler.start(cubed=True)
            former = output.getvalue()
            scrambler.print_scramble_frame('R', is_complete=False)
            scrambler.print_scramble_frame('', is_complete=True)
            scrambler.close_scramble('skipped')
        self.addCleanup(SCREEN.live, None)
        self.assertEqual(output.getvalue(), former)
        self.assertIn(MOVES, former)
        self.assertNotRegex(former, r'[│╭●\x1b]')

    def test_nothing_to_draw(self) -> None:
        """Before the first scramble, there is no line to draw."""
        self.assertEqual(
            LoneScrambler().draw_scramble(current_theme(), 100), [],
        )


if __name__ == '__main__':
    unittest.main()
