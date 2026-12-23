"""What a cube says of itself, once connected."""
from typing import NamedTuple

from rich.text import Text

from term_timer.interface.design.bricks.message import message
from term_timer.interface.design.bricks.status import CRITICAL_BATTERY
from term_timer.interface.design.bricks.status import LOW_BATTERY
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.plain import plain
from term_timer.interface.design.theme import TerminalTheme


class CubeReport(NamedTuple):
    """
    A cube, whatever is unknown being None.

    Attributes:
        name: What it is called, its version included.
        battery: Its level, in percents.
        charging: Whether it is being charged.
        gyroscope: Whether its gyroscope is followed.

    """

    name: str
    battery: int | None = None
    charging: bool = False
    gyroscope: bool | None = None


def facts(cube: CubeReport) -> list[tuple[str, str]]:
    """
    Tell what is known of a cube.

    Returns:
        The facts, with the name of their style.

    """
    known = [(f'{ cube.name } connected', 'text')]
    if cube.battery is not None:
        style = 'dim'
        if cube.battery <= LOW_BATTERY:
            style = 'bold caution'
        if cube.battery <= CRITICAL_BATTERY:
            style = 'bold bad'
        known.append((f'battery { cube.battery }%', style))
    if cube.charging:
        known.append(('charging', 'dim'))
    if cube.gyroscope is not None:
        known.append((
            f'gyroscope { "on" if cube.gyroscope else "off" }', 'dim',
        ))

    return known


def draw_connected(
        cube: CubeReport, theme: TerminalTheme, width: int,
) -> list[Text]:
    """
    Say that a cube is there.

    Args:
        cube: What is known of it.
        theme: The theme to take the colours from.
        width: Columns available.

    Returns:
        The lines, none wider than asked.

    """
    return message(
        theme, 'good',
        paint(theme, (' · ', 'dim')).join(
            paint(theme, (hold(text), style)) for text, style in facts(cube)
        ),
        width,
    )


def plain_connected(cube: CubeReport) -> list[str]:
    """
    Say the same thing for a file.

    Args:
        cube: What is known of it.

    Returns:
        A single line.

    """
    return [plain(', '.join(text for text, _ in facts(cube)))]
