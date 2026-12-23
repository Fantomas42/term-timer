"""Display of the scramble being applied."""
import re
import sys
from typing import TYPE_CHECKING

from cubing_algs.algorithm import Algorithm

if TYPE_CHECKING:
    from rich.console import Console as RichConsole

MARKUP_TAG_RE = re.compile(r'\[/?[^\]]*\]')


class Scrambler:
    """Mixin displaying the scramble being applied."""

    if TYPE_CHECKING:
        # Attributes from Console mixin
        console: RichConsole

        # Methods from Terminal mixin
        def clear_line(self, *, full: bool) -> None:
            """Clear the current terminal line."""
            ...

        def back(self, size: int) -> None:
            """Move cursor back by specified number of characters."""
            ...

    def __init__(self) -> None:
        """Start without any scramble displayed."""
        super().__init__()

        self.scramble = Algorithm()
        self.scramble_oriented = Algorithm()

        self.counter: int = 0

        self.misoriented_signaled = False

        self.printed_tokens: list[str] = []
        self.printed_width = 0

    def reset_scramble_frame(self) -> None:
        """
        Forget the scramble line currently on screen.

        The incremental redraw assumes the cursor sits where the previous
        frame left it. Anything else printing in between invalidates that
        assumption, and so does starting a new attempt.
        """
        self.printed_tokens = []
        self.printed_width = 0

    def print_scramble_frame(self, out: str, *, is_complete: bool) -> None:
        """
        Redraw the scramble line, rewriting only what changed.

        The line is prefix stable: it grows by one move most of the time, and
        only the last move changes style. Rewriting it whole makes the cursor
        sweep the entire line at every move, which reads as flickering. This
        rewinds to the first token that differs and reprints from there, the
        way `print_timer` rewinds over the time field.

        The rewind, the blanking of the stale tail and the new tail all land
        in a single write, because backspaces and spaces do not flush.

        Args:
            out: The formatted scramble progress, with Rich markup.
            is_complete: Whether the scramble has been fully completed.

        """
        prefix = f'[applied]Applying #{ self.counter }:[/applied]'

        if is_complete:
            # The completion message holds several tags separated by spaces,
            # so it cannot be split into individually balanced tokens.
            tokens = [prefix, out.strip()]
        else:
            tokens = [prefix, *out.split()]

        if tokens == self.printed_tokens:
            return

        if not self.printed_tokens:
            # First frame: the cursor sits wherever the previous display
            # left it, at the end of the prompt line, which has to go.
            self.clear_line(full=True)

        widths = [
            len(MARKUP_TAG_RE.sub('', token))
            for token in tokens
        ]

        common = 0
        for printed, token in zip(self.printed_tokens, tokens, strict=False):
            if printed != token:
                break
            common += 1

        width = sum(widths) + len(tokens) - 1

        # Column where the first differing token starts, just past the
        # separator preceding it, capped at the end of the line for a new
        # frame that is a strict prefix of the printed one.
        head_width = min(sum(widths[:common]) + common, width)
        stale = self.printed_width - head_width

        if stale > 0:
            self.back(stale)
            print(' ' * stale, end='')  # ruff: ignore[print]
            self.back(stale)

        tail = ' '.join(tokens[common:])
        if tail:
            if stale < 0:
                print(' ' * -stale, end='')  # ruff: ignore[print]
            self.console.print(tail, end='')
        else:
            # The blanking above is the whole frame, nothing flushes it.
            sys.stdout.flush()

        self.printed_tokens = tokens
        self.printed_width = width
