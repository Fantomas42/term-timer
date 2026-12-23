"""Tests for the line of the scramble being applied."""
import unittest

from term_timer.interface.console import Console
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import current_theme
from term_timer.interface.scrambler import Scrambler


class LiveScrambler(Scrambler, Console):
    """Scrambler writing its line where it lives."""


class TestPrintScrambleFrame(unittest.TestCase):
    """The line is whole at every move, whatever was there."""

    def setUp(self) -> None:
        """Apply the first scramble."""
        self.scrambler = LiveScrambler()
        self.scrambler.counter = 1
        self.addCleanup(SCREEN.live, None)

    def frame(
            self, out: str, *, is_complete: bool = False, width: int = 200,
    ) -> list[str]:
        """
        Draw a frame.

        Returns:
            Its lines.

        """
        self.scrambler.print_scramble_frame(out, is_complete=is_complete)
        self.assertIsNotNone(SCREEN.block)
        assert SCREEN.block is not None  # ruff: ignore[assert]

        return [
            str(line).rstrip() for line in SCREEN.block(current_theme(), width)
        ]

    def test_moves(self) -> None:
        """Moves come, are taken back, and come again."""
        for out, line in (
                ('z2 ', 'z2'),
                ('z2 [moves]R[/moves] ', 'z2 R'),
                ('z2 [move]R[/move] [moves]U[/moves] ', 'z2 R U'),
                ('z2 [moves]R[/moves] ', 'z2 R'),
                ('', ''),
        ):
            with self.subTest(line):
                self.assertEqual(
                    self.frame(out), [f'Applying #1: { line }'.rstrip()],
                )

    def test_completion(self) -> None:
        """The scramble done says how to go on."""
        self.assertEqual(
            self.frame(
                '[result]Cube scrambled ![/result] [consign]Go.[/consign]',
                is_complete=True,
            ),
            ['Applying #1: Cube scrambled ! Go.'],
        )

    def test_narrow(self) -> None:
        """No move is lost on a terminal too narrow for them."""
        moves = "R U R' U' F2 L D2 B' R U R' U' F2 L D2 B' R U R' U'"
        lines = self.frame(f'[move]{ moves }[/move]', width=40)
        self.assertGreater(len(lines), 1)
        self.assertLessEqual(max(map(len, lines)), 40)
        self.assertEqual(' '.join(lines), f'Applying #1: { moves }')

    def test_styles(self) -> None:
        """The door gets styles, never a former name it does not know."""
        self.frame('[move]F[/move] [caution]R[/caution]')
        assert SCREEN.block is not None  # ruff: ignore[assert]
        for line in SCREEN.block(current_theme(), 80):
            assert not isinstance(line, str)  # ruff: ignore[assert]
            self.assertNotIn(str, {type(span.style) for span in line.spans})
