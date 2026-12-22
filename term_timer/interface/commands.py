"""Prompt of the commands answering a solve, and its help."""
from typing import TYPE_CHECKING

from term_timer.constants import COMMANDS
from term_timer.constants import Command

if TYPE_CHECKING:
    from rich.console import Console as RichConsole

    from term_timer.bluetooth.interface import BluetoothInterface


class CommandPrompt:
    """Mixin displaying the commands offered once a solve is over."""

    if TYPE_CHECKING:
        # Attributes from Console mixin
        console: RichConsole

        # Attributes from Scrambler mixin
        counter: int

        # Attributes from Bluetooth mixin
        bluetooth_interface: BluetoothInterface | None

    def __init__(self) -> None:
        """Start without any prompt displayed."""
        super().__init__()

        # Prompt on screen, asked again once the help is unfolded
        self.save_commands: tuple[str, str, list[str]] = ('', '', [])

    @staticmethod
    def group_commands(tokens: list[str]) -> list[list[Command]]:
        """
        Split the commands offered into the groups they belong to.

        Only consecutive commands are gathered: the order the prompt
        offers them in is never rearranged, a group interrupted is a
        group closed.

        Args:
            tokens: Commands offered, as keys of `COMMANDS`.

        Returns:
            The commands, one list per group, in the order given.

        """
        groups: list[list[Command]] = []
        current = ''

        for token in tokens:
            command = COMMANDS[token]
            if command.group != current:
                groups.append([])
                current = command.group
            groups[-1].append(command)

        return groups

    def commands_line(
            self,
            title: str,
            lead: str,
            tokens: list[str],
    ) -> None:
        """
        Display the one line prompt of the commands answering a solve.

        The line is deliberately short: it stays on screen until a key
        or a gesture answers it, and `clear_line` only wipes one
        physical line, so an enrolled prompt would leave residues.
        Naming every command is the job of `commands_help`, unfolded on
        demand by the help key.

        Groups are set apart, so the keys read as the few questions
        they answer instead of one run of parentheses. A group whose
        commands are all carried by the lead prints nothing.

        Args:
            title: Word introducing the prompt, before the counter.
            lead: Default action of the prompt, empty when the keys
                carry it themselves.
            tokens: Commands offered, as keys of `COMMANDS`.

        """
        self.save_commands = (title, lead, tokens)

        parts: list[str] = []

        for group in self.group_commands([*tokens, 'help']):
            keys = '/'.join(
                f'[key]{ command.short }[/key]'
                for command in group
                if command.short
            )
            if keys:
                parts.append(keys)

        line = ' '.join(f'[{ part }]' for part in parts)

        self.console.print(
            f'[actions]{ title.ljust(8) } #{ self.counter }:[/actions] '
            f'{ lead } or '
            f'{ line }.',
            style='consign',
            end='',
        )

    @staticmethod
    def command_cap(text: str) -> str:
        """
        Pad a key, a gesture or their column header into a cap.

        Args:
            text: Content of the cap.

        Returns:
            The content, breathing on both sides.

        """
        return f' { text } '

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

        commands = [COMMANDS[token] for token in tokens]
        cubed = self.bluetooth_interface is not None

        title = f'Commands #{ self.counter }:'
        # Keys and gestures are drawn as the caps they are pressed on,
        # a space wider than their text on each side. The headers sit
        # on the edge of those caps and not on their text: the filled
        # block is what the eye reads as the start of the column.
        keyboard = 'Keyboard'
        labels = max(len(title), *(len(c.label) for c in commands)) + 1
        keyboards = max(
            len(keyboard),
            *(len(self.command_cap(c.keyboard)) for c in commands),
        ) + 1

        # The title is padded by hand: its markup would be counted in
        # by `ljust`, and colored by the badge if it were padded first.
        header = (
            f'[commands]{ title }[/commands]'
            f'{ " " * (labels - len(title)) }{ keyboard }'
        )
        if cubed:
            header += f'{ " " * (keyboards - len(keyboard)) }Cube'
        self.console.print(header, style='title')

        for command in commands:
            cap = self.command_cap(command.keyboard)
            line = (
                f'[consign]{ command.label.ljust(labels) }[/consign]'
                f'[keycap]{ cap }[/keycap]'
            )
            if cubed:
                line += ' ' * (keyboards - len(cap))
                line += (
                    f'[cubecap]{ self.command_cap(command.cube) }[/cubecap]'
                    if command.cube
                    else f'[muted]{ self.command_cap("---") }[/muted]'
                )
            self.console.print(line)

        if cubed:
            self.console.print(
                'Cube commands are two moves that undo each other.',
                style='comment',
            )
