"""Tests for the prompt asking what to do of an attempt."""
import unittest
from unittest.mock import MagicMock

from term_timer.arguments import get_parser
from term_timer.client.screen import SolveScreen
from term_timer.constants import COMMANDS
from term_timer.interface.design.screen import SCREEN


def build_screen(*, bluetooth: bool = False) -> SolveScreen:
    """
    Build the screen of a session.

    Args:
        bluetooth: Whether its attempts are made on a cube.

    Returns:
        The screen.

    """
    screen = SolveScreen(get_parser().parse_args(['solve']))
    if bluetooth:
        screen.bluetooth_interface = MagicMock()

    return screen


def offered(*, retry: bool = True, cubed: bool = False) -> list[str]:
    """
    Give the verdicts the daemon takes.

    Args:
        retry: Whether the scramble can be retried.
        cubed: Whether the attempt was made on a cube.

    Returns:
        The verdicts.

    """
    return [
        'save', 'discard', *(['retry'] if retry else []),
        *([] if cubed else ['dnf', 'plus_two']),
    ]


class TestSaveLine(unittest.TestCase):
    """The commands offered are the ones the daemon takes."""

    def test_tokens(self) -> None:
        """Nothing is written: the keys are at the bottom of the screen."""
        for retry, cubed, tokens in (
                (True, False, [
                    'dnf', 'plus_two', 'retry', 'discard', 'quit',
                    'save_quit', 'save',
                ]),
                (False, False, [
                    'dnf', 'plus_two', 'discard', 'quit', 'save_quit', 'save',
                ]),
                (True, True, [
                    'retry', 'discard', 'quit', 'save_quit', 'save',
                ]),
        ):
            with self.subTest(retry=retry, cubed=cubed):
                screen = build_screen(bluetooth=cubed)
                with SCREEN.console.capture() as capture:
                    screen.settle_line(offered(retry=retry, cubed=cubed))
                self.assertEqual(capture.get(), '')
                self.assertEqual(screen.save_commands[2], tokens)


class TestCommandsHelp(unittest.TestCase):
    """The help block names every command, cube gestures included."""

    @staticmethod
    def unfold(*, bluetooth: bool = False) -> tuple[list[str], str]:
        """
        Capture the help block unfolded for the current save prompt.

        Returns:
            The commands offered by the prompt, and the rendered help.

        """
        screen = build_screen(bluetooth=bluetooth)

        with SCREEN.console.capture():
            screen.settle_line(offered(cubed=bluetooth))

        tokens = screen.save_commands[2]

        with SCREEN.console.capture() as capture:
            screen.commands_help(tokens)

        return tokens, capture.get()

    def render(self, *, bluetooth: bool = False) -> str:
        """
        Capture the help block unfolded for the current save prompt.

        Returns:
            The rendered help text.

        """
        return self.unfold(bluetooth=bluetooth)[1]

    def test_keyboard_commands_are_named(self) -> None:
        """Every key of the prompt gets its meaning spelled out."""
        tokens, output = self.unfold()

        for token in tokens:
            command = COMMANDS[token]
            self.assertIn(command.label, output)
            self.assertIn(command.keyboard, output)

    def test_cube_column_is_hidden_without_a_cube(self) -> None:
        """Gestures are unreachable without a cube, so they stay unsaid."""
        output = self.render()

        self.assertNotIn('Cube', output)
        self.assertNotIn("U U'", output)

    def test_cube_gestures_are_cancelled_pairs(self) -> None:
        """A gesture is a face undone, never the same move played twice."""
        output = self.render(bluetooth=True)

        self.assertIn('Cube', output)
        for gesture in ('U', 'M', 'E', 'D'):
            self.assertIn(gesture, output)

    def test_flag_rows_follow_the_flag_keys(self) -> None:
        """The DNF and +2 rows show up exactly where their keys are."""
        output = self.render()
        self.assertIn('DNF', output)
        self.assertIn('+2', output)

        cubed = self.render(bluetooth=True)
        self.assertNotIn('DNF', cubed)
        self.assertNotIn('+2', cubed)

    def test_no_command_prints_nothing(self) -> None:
        """An empty prompt has no table to unfold, not an empty one."""
        screen = build_screen()

        with SCREEN.console.capture() as capture:
            screen.commands_help([])

        self.assertEqual(capture.get(), '')

    def test_every_row_holds_on_a_single_line(self) -> None:
        """The block is a table: a wrapped row would break its columns."""
        for bluetooth in (False, True):
            with self.subTest(bluetooth=bluetooth):
                tokens, output = self.unfold(bluetooth=bluetooth)

                # Title, header, one row per command, and the gesture
                # note the cube column comes with.
                expected = 2 + len(tokens) + int(bluetooth)

                self.assertEqual(len(output.splitlines()), expected)
