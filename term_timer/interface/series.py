"""Configurable rolling-average series rendering for solves."""
from typing import TYPE_CHECKING

from term_timer.formatter import format_delta
from term_timer.formatter import format_time
from term_timer.interface.console import theme

if TYPE_CHECKING:
    from rich.console import Console as RichConsole


# Generic style used when a series token has no dedicated console style
SERIES_STYLE_FALLBACK = 'average'

# Emoji celebrating a freshly broken record, per series entry, with a
# generic fallback for any size/kind not listed
SERIES_RECORD_EMOJI: dict[tuple[str, int], str] = {
    ('ao', 5): '💥',
    ('ao', 12): '💪',
    ('ao', 100): '👑',
    ('ao', 1000): '🏆',
}
SERIES_RECORD_EMOJI_FALLBACK = '✨'


def series_label(token: str) -> str:
    """
    Name an average.

    Args:
        token: Its token, such as ``ao5``.

    Returns:
        ``Ao5``.

    """
    return token.capitalize()


def record_name(kind: str) -> tuple[str, str]:
    """
    Name a record.

    Args:
        kind: ``single``, or the token of an average.

    Returns:
        Its emoji and its name.

    """
    if kind == 'single':
        return '🚀', 'New PB!'

    return (
        SERIES_RECORD_EMOJI.get(
            (kind[:2], int(kind[2:])), SERIES_RECORD_EMOJI_FALLBACK,
        ),
        f'Best { series_label(kind) }',
    )


class SeriesReporter:
    """
    Mixin rendering configurable rolling-average series for solves.

    The averages and the records come from the daemon, which chooses the
    series: a solve and a training draw them the same way.
    """

    if TYPE_CHECKING:
        # Attributes from Console mixin
        console: RichConsole

        # Attributes from Scrambler mixin
        counter: int

    @staticmethod
    def series_style(token: str) -> str:
        """
        Return the console style for a series token, with a fallback.

        Args:
            token: Series token such as ``ao5`` or ``mo3``.

        Returns:
            The dedicated style name when one exists in the theme, otherwise
            the generic ``average`` fallback style.

        """
        return token if token in theme else SERIES_STYLE_FALLBACK

    @staticmethod
    def series_label(kind: str, size: int) -> str:
        """
        Format a human-readable label for a series entry.

        Args:
            kind: Series kind (``mo``, ``ao``, ``mb`` or ``mw``).
            size: Window size of the average.

        Returns:
            Capitalised label such as ``Ao5`` or ``Mo3``.

        """
        return series_label(f'{ kind }{ size }')

    @classmethod
    def series_line(
            cls,
            delta: int,
            averages: list[tuple[str, int, int]],
            *,
            suffix: str = '',
    ) -> str:
        """
        Spell the delta and the averages following a solve.

        Args:
            delta: Difference with the previous solve.
            averages: Kind, size and value of each average.
            suffix: Extra markup appended at the end of the line.

        Returns:
            Rich-formatted line.

        """
        parts = [format_delta(delta)]

        for kind, size, value in averages:
            style = cls.series_style(f'{ kind }{ size }')
            label = cls.series_label(kind, size)
            parts.append(
                f'[{ style }]{ label } { format_time(value) }[/{ style }]',
            )

        line = ' '.join(parts)
        if suffix:
            line += f' { suffix }'

        return line

    def print_record(self, kind: str, value: int, previous: int) -> None:
        """
        Print the line celebrating a record.

        Args:
            kind: ``single``, or the token of an average.
            value: The new record.
            previous: The former one.

        """
        emoji, label = record_name(kind)

        self.console.print(
            f'[record]{ emoji }'
            f'{ label.center(9 + len(str(self.counter))) }[/record]',
            f'[best]{ format_time(value) }[/best]',
            format_delta(value - previous),
        )
