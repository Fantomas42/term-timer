"""Status bar: what is under way and what it hangs on, in a single line."""
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final
from typing import Literal
from typing import NamedTuple

from rich.style import Style
from rich.text import Span
from rich.text import Text

from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import as_text
from term_timer.interface.design.bricks.text import cut
from term_timer.interface.design.theme import TerminalTheme

SessionKind = Literal[
    'solve', 'daily', 'ghost', 'train', 'drill', 'battle',
]

# Tag of each kind of session, by its name in the theme
KIND_LABELS: Final[dict[SessionKind, str]] = {
    'solve': 'solve',
    'daily': 'daily',
    'ghost': 'ghost',
    'train': 'trainer',
    'drill': 'driller',
    'battle': 'battle',
}

# Battery of the cube, in percents, from which it is an alert
LOW_BATTERY: Final = 30
CRITICAL_BATTERY: Final = 15

# Columns left to a name when room is short
SHORT_NAME: Final = 14

# What leaves when room is short, once every text is shortened, the first
# ones first. What is not here never leaves: a cube or a daemon lost, a
# battery running out.
DEPARTURES: Final[tuple[frozenset[str], ...]] = (
    frozenset({'inspection', 'metronome'}),
    frozenset({'gyroscope'}),
    frozenset({'size'}),
    frozenset({'battery'}),
    frozenset({'name'}),
    frozenset({'cube'}),
    frozenset({'routine', 'count'}),
    frozenset({'kind', 'free play', 'daemon outdated'}),
)


@dataclass(frozen=True, kw_only=True)
class Status:
    """What the bar tells of a session, whatever is unknown left out."""

    kind: SessionKind
    name: str
    size: str = '3x3x3'
    count: str = ''
    # Place in a routine: "3/4"
    routine: str = ''
    free_play: bool = False
    # Seconds of inspection, and between two beats
    inspection: int = 0
    metronome: float = 0
    # No cube: the keyboard
    cube: str = ''
    # Nobody plays here: neither a cube nor a keyboard is missing
    watching: bool = False
    cube_lost: bool = False
    battery: int | None = None
    gyroscope: bool = False
    # How the gyroscope sees the cube held, "DF?" when its front is only
    # supposed, and whether it is another hold than the usual one
    hold: str = ''
    turned: bool = False
    daemon: Literal['', 'outdated', 'gone'] = ''

    @property
    def server(self) -> str:
        """What the session is hosted by."""
        return 'arena' if self.kind == 'battle' else 'daemon'

    @property
    def by_hand(self) -> str:
        """What there is instead of a cube, which a battle cannot do without."""
        if self.watching:
            return 'watching'

        return 'no cube' if self.kind == 'battle' else '⌨ keyboard'


class Item(NamedTuple):
    """A part of the bar, what it is called, and its shorter text."""

    key: str
    text: Text
    short: Text | None = None


def piece(text: str, style: Style) -> Text:
    """
    Write a part of the bar, on a single line whatever a name holds.

    Returns:
        The text.

    """
    return Text(as_text(text.replace('\n', ' ')).plain, spans=[
        Span(0, len(text), style),
    ])


def told(theme: TerminalTheme, text: str, name: str = 'dim') -> Text:
    """
    Write a plain text of the bar.

    Returns:
        The text, in a colour that can be read on the bar.

    """
    return piece(text, theme.bar_style(name))


def tag(theme: TerminalTheme, text: str, name: str) -> Text:
    """
    Write a tag: the kind of the session, or an alert.

    Returns:
        The text, on a background of its own.

    """
    return piece(f' { text } ', theme.label(name) + Style(bold=True))


def hold_text(theme: TerminalTheme, state: Status) -> Text:
    """
    Tell that the gyroscope is followed, and the hold it sees.

    No alert: turning the cube is part of a solve. The sign and the colour
    only say that it is not where a scramble is read from.

    Returns:
        The text.

    """
    if not state.hold:
        return told(theme, 'gyro')
    if not state.turned:
        return told(theme, f'gyro { state.hold }')

    return Text.assemble(
        told(theme, 'gyro '), told(theme, f'▲ { state.hold }', 'caution'),
    )


def session_items(theme: TerminalTheme, state: Status) -> Iterator[Item]:
    """
    Tell what is under way, on the left.

    Yields:
        The items, in their order.

    """
    yield Item('kind', tag(
        theme, state.kind.upper(), KIND_LABELS[state.kind],
    ))
    if state.routine:
        yield Item(
            'routine',
            told(theme, f'Routine { state.routine }', 'routine'),
            told(theme, f'R { state.routine }', 'routine'),
        )
    if state.name:
        name = told(theme, state.name, 'text')
        name.stylize(Style(bold=True))
        yield Item('name', name, cut(name, SHORT_NAME))
    if state.size:
        yield Item('size', told(theme, state.size))
    if state.count:
        yield Item('count', told(theme, state.count, 'text'))
    if state.free_play:
        yield Item(
            'free play',
            tag(theme, 'FREE PLAY', 'caution'), tag(theme, 'FREE', 'caution'),
        )
    if state.inspection:
        yield Item(
            'inspection', told(theme, f'inspection { state.inspection }s'),
        )
    if state.metronome:
        yield Item('metronome', told(theme, f'♩ { state.metronome:g}s'))


def device_items(theme: TerminalTheme, state: Status) -> Iterator[Item]:
    """
    Tell what the session hangs on, on the right.

    Yields:
        The items, in their order.

    """
    if state.daemon == 'outdated':
        yield Item(
            'daemon outdated',
            tag(theme, f'▲ { state.server } outdated', 'caution'),
            tag(theme, f'▲ { state.server }', 'caution'),
        )
    elif state.daemon == 'gone':
        yield Item(
            'daemon gone',
            tag(theme, f'✕ { state.server } gone', 'bad'),
            tag(theme, f'✕ { state.server }', 'bad'),
        )

    # Nothing else is known of a cube that is lost
    if state.cube_lost:
        yield Item(
            'cube gone',
            tag(theme, '✕ cube gone', 'bad'), tag(theme, '✕ cube', 'bad'),
        )
        return
    if not state.cube:
        yield Item('cube', told(theme, state.by_hand))
        return

    light = told(theme, '● ', 'good')
    yield Item(
        'cube',
        Text.assemble(light, told(theme, state.cube, 'device')),
        Text.assemble(light, told(theme, 'cube', 'device')),
    )
    if state.battery is not None:
        if state.battery > LOW_BATTERY:
            yield Item('battery', told(theme, f'{ state.battery }%'))
        else:
            critical = state.battery <= CRITICAL_BATTERY
            yield Item('battery low', tag(
                theme, f'▲ { state.battery }%',
                'bad' if critical else 'caution',
            ))
    if state.gyroscope:
        yield Item('gyroscope', hold_text(theme, state))


def status(theme: TerminalTheme, state: Status, width: int) -> list[Text]:
    """
    Draw the status bar.

    When room is short, every text is shortened, then the least useful
    items leave one after the other.

    Args:
        theme: The theme to take the colours from.
        state: What there is to tell.
        width: Columns of the bar.

    Returns:
        A single line, exactly as wide as asked.

    """
    separator = told(theme, ' · ')
    sides = [
        list(session_items(theme, state)), list(device_items(theme, state)),
    ]

    def build(gone: frozenset[str], *, short: bool) -> tuple[Text, Text]:
        left, right = (
            separator.join(
                item.short if short and item.short else item.text
                for item in items if item.key not in gone
            )
            for items in sides
        )
        return Text.assemble(' ', left), Text.assemble(right, ' ')

    left, right = build(frozenset(), short=False)
    gone: frozenset[str] = frozenset()
    for leaving in (frozenset[str](), *DEPARTURES):
        if left.cell_len + right.cell_len < width:
            break
        gone |= leaving
        left, right = build(gone, short=True)

    # Alerts alone hold in some thirty columns: a line too long would fold,
    # and move everything above it
    line = align(cut(
        Text.assemble(align(left, width - right.cell_len), right), width,
    ), width)
    line.stylize_before(theme.bar_fill)

    return [line]
