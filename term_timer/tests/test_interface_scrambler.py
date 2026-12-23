"""Tests for interface scrambler."""
import re
import unittest
from contextlib import redirect_stdout
from io import StringIO

from rich.console import Console as RichConsole
from rich.theme import Theme

from term_timer.interface.console import theme
from term_timer.interface.scrambler import Scrambler
from term_timer.interface.terminal import Terminal

ANSI_ESCAPE_RE = re.compile(r'\x1b\[[0-9;]*m')


class RecordingScrambler(Terminal, Scrambler):
    """Scrambler using the real Terminal primitives, over a fixed width."""

    def __init__(self) -> None:
        """Initialize with a console forced to a terminal of known width."""
        super().__init__()

        self.console = RichConsole(
            highlighter=None,
            theme=Theme(theme),
            force_terminal=True,
            width=200,
        )


class TestPrintScrambleFrame(unittest.TestCase):
    """Tests for the incremental redraw of the scramble line."""

    def setUp(self) -> None:
        """Test setup."""
        self.scrambler = RecordingScrambler()
        self.scrambler.counter = 1
        self.session = ''

    def frame(self, out: str, *, is_complete: bool = False) -> str:
        """
        Draw a frame and return everything the terminal received.

        Both the Rich console and the builtin prints of the Terminal mixin
        go through stdout, so redirecting it captures the frame in order,
        exactly as a terminal would see it.

        Returns:
            The bytes written for this frame.

        """
        buffer = StringIO()
        with redirect_stdout(buffer):
            self.scrambler.print_scramble_frame(out, is_complete=is_complete)

        written = buffer.getvalue()
        self.session += written

        return written

    def render(self) -> str:
        """
        Replay every frame drawn so far and return the visible line.

        The incremental redraw only makes sense as a whole: a frame moves
        the cursor back over what the previous one wrote. Replaying the
        stream the way a terminal does is the only way to see the line the
        user actually has in front of them.

        Returns:
            The content of the line, trailing blanks stripped.

        """
        line: list[str] = []
        column = 0

        for char in ANSI_ESCAPE_RE.sub('', self.session):
            if char == '\r':
                column = 0
            elif char == '\b':
                column = max(0, column - 1)
            else:
                line.extend(' ' * (column + 1 - len(line)))
                line[column] = char
                column += 1

        return ''.join(line).rstrip()

    def test_first_frame_prints_everything(self) -> None:
        """Test first frame prints the prefix and the whole move list."""
        written = self.frame('[move]F[/move] [moves]R[/moves] ')

        self.assertNotIn('\b', written)
        self.assertIn('Applying #1:', written)
        self.assertIn('F', written)
        self.assertIn('R', written)
        self.assertEqual(self.scrambler.printed_width, len('Applying #1: F R'))

    def test_appended_move_only_rewrites_the_tail(self) -> None:
        """Test appending a move rewrites the two last tokens only."""
        self.frame('[move]F[/move] [moves]R[/moves] ')

        written = self.frame(
            '[move]F[/move] [move]R[/move] [moves]U[/moves] ',
        )

        # 'R' changed style, 'U' is new: rewind over 'R' and its separator.
        self.assertEqual(written.count('\b'), len(' R'))
        self.assertNotIn('F', written)
        self.assertIn('R', written)
        self.assertIn('U', written)
        self.assertEqual(
            self.scrambler.printed_width, len('Applying #1: F R U'),
        )

    def test_growing_line_writes_no_blanking(self) -> None:
        """Test a growing line never blanks anything."""
        self.frame('[move]F[/move] [moves]R[/moves] ')

        written = self.frame(
            '[move]F[/move] [move]R[/move] [moves]U[/moves] ',
        )

        self.assertNotIn('  ', written)

    def test_style_only_change_is_rewritten(self) -> None:
        """Test a token whose style alone changed is rewritten."""
        first = self.frame('[moves]F[/moves] ')
        second = self.frame('[move]F[/move] ')

        self.assertNotEqual(first, second)
        self.assertEqual(second.count('\b'), 2 * len('F'))
        self.assertIn('F', second)

    def test_shrinking_line_blanks_the_stale_tail(self) -> None:
        """Test a cancellation blanks what the shorter line leaves behind."""
        self.frame('[move]L[/move] [moves]L[/moves] ')

        written = self.frame('[moves]L2[/moves] ')

        # 'L L' (3 columns) becomes 'L2' (2 columns), the extra column
        # would stay on screen without blanking.
        self.assertIn(' ' * len('L L'), written)
        self.assertEqual(written.count('\b'), 2 * len('L L'))
        self.assertEqual(self.scrambler.printed_width, len('Applying #1: L2'))

    def test_emptied_line_is_blanked_without_tail(self) -> None:
        """Test a frame reduced to its prefix still blanks the old tail."""
        self.frame('[moves]R[/moves] ')

        written = self.frame('')

        self.assertEqual(written.count('\b'), 2 * len(' R'))
        self.assertIn(' ' * len(' R'), written)
        self.assertEqual(self.scrambler.printed_width, len('Applying #1:'))

    def test_completion_message_is_a_single_token(self) -> None:
        """Test the completion message is redrawn as one atomic token."""
        self.frame('[move]F[/move] [moves]R[/moves] ')

        written = self.frame(
            '[result]Cube scrambled ![/result] [consign]Go.[/consign]',
            is_complete=True,
        )

        self.assertIn('Cube scrambled !', written)
        self.assertIn('Go.', written)
        self.assertEqual(
            self.scrambler.printed_width,
            len('Applying #1: Cube scrambled ! Go.'),
        )

    def test_identical_frame_writes_nothing(self) -> None:
        """Test redrawing an unchanged frame emits no output at all."""
        self.frame('[move]F[/move] [moves]R[/moves] ')

        self.assertEqual(self.frame('[move]F[/move] [moves]R[/moves] '), '')

    def test_reset_forces_a_full_redraw(self) -> None:
        """Test resetting the frame state reprints the whole line."""
        self.frame('[move]F[/move] [moves]R[/moves] ')

        self.scrambler.reset_scramble_frame()
        written = self.frame('[move]F[/move] [moves]R[/moves] ')

        self.assertNotIn('\b', written)
        self.assertIn('Applying #1:', written)

    def test_regrown_line_restores_the_separator(self) -> None:
        """Test a line regrown from its prefix separates its tail."""
        self.frame('[moves]R[/moves] ')
        self.frame('')

        written = self.frame('[moves]R[/moves] ')

        # The cursor sits at the end of the prefix, the separator it
        # would have overwritten was never written.
        self.assertIn(' ', written)
        self.assertEqual(
            self.scrambler.printed_width, len('Applying #1: R'),
        )

    def test_orientation_only_frame_then_move(self) -> None:
        """Test a move following an orientation only frame is separated."""
        self.frame('z2 ')

        self.frame('z2 [moves]R[/moves] ')

        self.assertEqual(
            self.render(), 'Applying #1: z2 R',
        )

    def test_cancelled_then_replayed_moves_keep_the_line_intact(self) -> None:
        """Test cancelling then replaying the scramble redraws it whole."""
        frames = [
            'z2 ',
            'z2 [moves]R[/moves] ',
            'z2 [move]R[/move] [moves]U[/moves] ',
            'z2 [moves]R[/moves] ',
            'z2 ',
            'z2 [moves]R[/moves] ',
            'z2 [move]R[/move] [moves]U[/moves] ',
        ]

        for out in frames:
            self.frame(out)

        self.assertEqual(self.render(), 'Applying #1: z2 R U')
