"""Prompt of the commands answering a solve, and its help."""
from functools import partial
from typing import TYPE_CHECKING

from term_timer.interface.screens.result import draw_commands
from term_timer.interface.screens.result import plain_commands

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Iterable

    from rich.text import Text

    from term_timer.bluetooth.interface import BluetoothInterface
    from term_timer.interface.design.theme import TerminalTheme


class CommandPrompt:
    """Mixin displaying the commands offered once a solve is over."""

    if TYPE_CHECKING:
        # Attributes from Scrambler mixin
        counter: int

        # Attributes from Bluetooth mixin
        bluetooth_interface: BluetoothInterface | None

        # Method of the class using the mixin
        def write_lines(
                self,
                draw: Callable[[TerminalTheme, int], Iterable[Text]],
                plain: Callable[[], Iterable[str]],
        ) -> None:
            """Write a screen on the console of the class."""
            ...

    def __init__(self) -> None:
        """Start without any prompt displayed."""
        super().__init__()

        # Prompt under way, asked again once the help is unfolded
        self.save_commands: tuple[str, str, list[str]] = ('', '', [])

    def commands_line(
            self,
            title: str,
            lead: str,
            tokens: list[str],
    ) -> None:
        """
        Note the commands answering a solve, for the help naming them.

        Nothing is written: the keys are at the bottom of the screen. A
        screen without them draws its own prompt there.

        Args:
            title: Word introducing the prompt.
            lead: Default action of the prompt.
            tokens: Commands offered, as keys of `COMMANDS`.

        """
        self.save_commands = (title, lead, tokens)

    def commands_help(self, tokens: list[str]) -> None:
        """
        Display every command answering a solve, keyboard and cube.

        The cube column only shows up once a cube is connected: without
        one the gestures are unreachable, and the flag keys it replaces
        are back.

        Args:
            tokens: Commands offered, as keys of `COMMANDS`.

        """
        if not tokens:
            return

        title = f'Commands #{ self.counter }'
        cubed = self.bluetooth_interface is not None
        self.write_lines(
            partial(draw_commands, title, tokens, cubed=cubed),
            partial(plain_commands, title, tokens, cubed=cubed),
        )
