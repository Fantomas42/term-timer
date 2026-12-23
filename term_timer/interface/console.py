"""Console theme configuration and Rich console instance."""
from rich.console import Console as RichConsole
from rich.text import Span
from rich.theme import Theme

from term_timer.config import UI_CONFIG
from term_timer.interface.design.bricks.text import wrap
from term_timer.interface.design.screen import SCREEN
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

    def live_line(self, line: str) -> None:
        """
        Write a line in place of the one living there.

        It is seen during a session only, and leaves nothing behind.

        Args:
            line: The line, its tags being those of the former styles.

        """
        text = self.console.render_str(line)
        # The door knows the names of the theme, not the former ones, and a
        # name nobody defined is no style, as elsewhere
        text.spans = [
            Span(start, end, self.console.get_style(style, default=''))
            for start, end, style in text.spans
        ]
        SCREEN.live(lambda _theme, width: wrap(text, width))


if __name__ == '__main__':
    for name, color in theme.items():
        console.print(
            f'[{ name }]{ name:>15}[/{ name }] : { color }',
        )
