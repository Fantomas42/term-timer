"""Display of the scramble being applied."""
from typing import TYPE_CHECKING

from cubing_algs.algorithm import Algorithm


class Scrambler:
    """Mixin displaying the scramble being applied."""

    if TYPE_CHECKING:
        # Methods from Console mixin
        def live_line(self, line: str) -> None:
            """Write a line in place of the one living there."""
            ...

    def __init__(self) -> None:
        """Start without any scramble displayed."""
        super().__init__()

        self.scramble = Algorithm()
        self.scramble_oriented = Algorithm()

        self.counter: int = 0

        self.misoriented_signaled = False

    def print_scramble_frame(
            self, out: str,
            *,
            is_complete: bool,  # ruff: ignore[unused-method-parameter]
    ) -> None:
        """
        Redraw the scramble line, in place of the former one.

        Args:
            out: The formatted scramble progress, with Rich markup.
            is_complete: Whether the scramble has been fully completed,
                for the screens drawing it differently.

        """
        self.live_line(
            f'[applied]Applying #{ self.counter }:[/applied] { out.strip() }',
        )
