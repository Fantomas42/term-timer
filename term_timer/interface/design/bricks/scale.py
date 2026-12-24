"""Scale: a value among the bands it can fall in."""
from collections.abc import Sequence
from typing import Final
from typing import NamedTuple

from rich.text import Text

from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.theme import TerminalTheme

LINE: Final = '─'
LIMIT: Final = '┼'
VALUE: Final = '●'


class Band(NamedTuple):
    """A band: its name, the name of its colour and where it ends."""

    name: str
    colour: str
    end: float


def scale(
        theme: TerminalTheme,
        value: float,
        bands: Sequence[Band],
        width: int,
        longest: int = 60,
) -> list[Text]:
    """
    Place a value in bands starting at 0, to be told by its number too.

    Args:
        theme: The theme to take the colours from.
        value: The value, one out of the scale being drawn at its end.
        bands: The bands in their order, their names being short.
        width: Columns available.
        longest: Columns the scale takes at most.

    Returns:
        The names of the bands, the scale and where each band ends.

    """
    size = min(longest, width)
    highest = bands[-1].end

    def place(number: float) -> int:
        return round(max(0., min(number, highest)) / highest * (size - 1))

    names, limits = [' '] * size, [' '] * size
    marks = []
    start = 0
    for band in bands:
        last = band is bands[-1]
        end = size if last else place(band.end)
        middle = start + (end - start - len(band.name)) // 2
        names[middle:middle + len(band.name)] = band.name
        marks += [(LINE, band.colour)] * (end - start)
        if not last:
            marks.append((LIMIT, band.colour))
            text = f'{ band.end:g}'
            left = end - len(text) // 2
            limits[left:left + len(text)] = text
        start = end + 1
    marks[place(value)] = (VALUE, 'bold text')

    return [
        paint(theme, (''.join(names).rstrip(), 'dim')),
        paint(theme, *marks),
        paint(theme, (''.join(limits).rstrip(), 'dim')),
    ]
