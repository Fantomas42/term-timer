"""Console theme configuration and Rich console instance."""
from rich.console import Console as RichConsole
from rich.theme import Theme

from term_timer.config import UI_CONFIG
from term_timer.interface.design.theme import former_styles

# The styles of the screens not redrawn yet. The others ask theirs to the
# theme of term_timer.interface.design.
theme: dict[str, str] = {**former_styles(), **UI_CONFIG}

console = RichConsole(highlighter=None, theme=Theme(theme))

# For the commands whose output is redirected to a file
error_console = RichConsole(
    highlighter=None, theme=Theme(theme), stderr=True,
)


class Console:
    """Mixin providing Rich console access for styled terminal output."""

    def __init__(self) -> None:
        """Initialize console mixin with Rich console instance."""
        super().__init__()

        self.console: RichConsole = console


if __name__ == '__main__':
    for name, color in theme.items():
        console.print(
            f'[{ name }]{ name:>15}[/{ name }] : { color }',
        )
