"""Tests for the prompt asking what to do of an attempt."""
import unittest
from unittest.mock import MagicMock

from term_timer.arguments import get_parser
from term_timer.client.screen import SolveScreen
from term_timer.constants import COMMANDS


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
    """The save prompt advertises the retry only when it is available."""

    @staticmethod
    def render(*, scramble: str = '', bluetooth: bool = False) -> str:
        """
        Capture the prompt.

        Returns:
            The rendered prompt text.

        """
        screen = build_screen(bluetooth=bluetooth)
        with screen.console.capture() as capture:
            screen.settle_line(offered(retry=not scramble, cubed=bluetooth))
        return capture.get()

    def test_retry_key_is_offered(self) -> None:
        """A drawn scramble shows the retry next to the discard."""
        output = self.render()

        self.assertIn('[r/z/k]', output)

    def test_retry_key_is_hidden_on_an_imposed_scramble(self) -> None:
        """An imposed scramble drops the retry but keeps the discard."""
        output = self.render(scramble="R U R' U'")

        self.assertNotIn('[r/z/k]', output)
        self.assertIn('[z/k]', output)

    def test_manual_flag_keys_are_kept(self) -> None:
        """Without a Bluetooth cube the DNF and +2 keys stay offered."""
        output = self.render()

        self.assertIn('[d/2]', output)

    def test_flag_keys_are_dropped_with_a_cube(self) -> None:
        """A connected cube reads the flag itself, the keys are inactive."""
        output = self.render(bluetooth=True)

        self.assertNotIn('[d/2]', output)

    def test_keys_are_grouped_by_the_question_they_answer(self) -> None:
        """The keys read as a few groups, not one run of keys."""
        self.assertIn('[d/2] [r/z/k] [q] [?]', self.render())

    def test_a_group_left_empty_is_not_separated(self) -> None:
        """The save is carried by the lead, its group prints nothing."""
        output = self.render()

        self.assertNotIn('[]', output)
        self.assertIn('Press any key to save and continue or [d/2]', output)

    def test_help_key_is_always_offered(self) -> None:
        """The prompt names no command but points at the ones it hides."""
        for output in (
                self.render(),
                self.render(bluetooth=True),
                self.render(scramble="R U R' U'"),
        ):
            self.assertIn('[?]', output)

    def test_prompt_holds_on_a_single_line(self) -> None:
        """
        The prompt never wraps, whatever it offers.

        `clear_line` wipes one physical line: an enrolled prompt would
        leave its first row on screen for the rest of the session.
        """
        for output in (
                self.render(),
                self.render(bluetooth=True),
                self.render(scramble="R U R' U'"),
        ):
            self.assertNotIn('\n', output)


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

        with screen.console.capture():
            screen.settle_line(offered(cubed=bluetooth))

        tokens = screen.save_commands[2]

        with screen.console.capture() as capture:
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

        with screen.console.capture() as capture:
            screen.commands_help([])

        self.assertEqual(capture.get(), '')

    def test_every_row_holds_on_a_single_line(self) -> None:
        """The block is a table: a wrapped row would break its columns."""
        for bluetooth in (False, True):
            with self.subTest(bluetooth=bluetooth):
                tokens, output = self.unfold(bluetooth=bluetooth)

                # Header, one row per command, and the gesture note
                # the cube column comes with.
                expected = 1 + len(tokens) + int(bluetooth)

                self.assertEqual(len(output.splitlines()), expected)
