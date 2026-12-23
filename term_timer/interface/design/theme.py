"""Colours of the terminal: a theme, and the choices of the user over it."""
from collections.abc import Iterator
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from itertools import chain
from pathlib import Path
from typing import Any
from typing import Final

import rtoml
from rich.color import Color
from rich.style import Style

from term_timer.config import DISPLAY_THEME
from term_timer.config import UI_CONFIG
from term_timer.server.design import DesignTheme

THEME_FILE: Final = Path(__file__).parent / 'theme.toml'

ROLES: Final = (
    'accent', 'good', 'caution', 'bad', 'dim', 'text', 'link', 'line', 'faint',
)

# WCAG level AA for a text of ordinary size
MINIMUM_CONTRAST: Final = 4.5

# Steps a colour takes at most to reach white or black
CONTRAST_STEPS: Final = 50

# Background luminance under which a colour is lightened, not darkened
DARK_LUMINANCE: Final = 0.2


@cache
def read_source() -> dict[str, Any]:
    """
    Read theme.toml, once.

    Returns:
        Its content.

    """
    return dict(rtoml.load(THEME_FILE))


def former_styles() -> dict[str, str]:
    """
    Give the styles of the screens not redrawn yet, backgrounds included.

    Returns:
        The Rich style of each name.

    """
    return dict(read_source()['former'])


def theme_titles() -> dict[str, str]:
    """
    List the themes that can be chosen.

    Returns:
        The title of each theme, by the name the configuration gives it.

    """
    return {
        name: theme['title']
        for name, theme in read_source()['themes'].items()
    }


def find_theme(name: str) -> str | None:
    """
    Find a theme by the name written in the configuration.

    Args:
        name: Name of the theme, in any case, empty for the default one.

    Returns:
        The name of the theme, None when it does not exist.

    """
    wanted = name.strip().lower() or str(read_source()['default'])

    return wanted if wanted in read_source()['themes'] else None


def readable(colour: str, background: str) -> str:
    """
    Lighten or darken a colour until it can be read on a background.

    Args:
        colour: The colour, as #rrggbb.
        background: What it is written on, as #rrggbb.

    Returns:
        The closest colour of the same hue reaching the minimum contrast.

    """
    dark = DesignTheme.luminance(background) < DARK_LUMINANCE
    target = 255 if dark else 0
    channels = [int(colour[index:index + 2], 16) for index in (1, 3, 5)]
    result = colour

    for step in range(CONTRAST_STEPS + 1):
        result = '#' + ''.join(
            f'{ round(value + (target - value) * step / CONTRAST_STEPS):02x}'
            for value in channels
        )
        if DesignTheme.contrast_ratio(result, background) >= MINIMUM_CONTRAST:
            break

    return result


@dataclass(frozen=True)
class Tone:
    """What a name is worth, before knowing where it is written."""

    colour: Color
    attributes: Style
    chosen: bool


class TerminalTheme:
    """
    The colours of a theme, the ``[ui]`` of the user laid over them.

    A name is a role, a sense, or an alias of a role. In a screen, a name
    is only ever a text colour: a background set by the user becomes the
    colour of the text. In the status bar, a tag keeps its background.

    A colour of the theme is corrected until it can be read. A colour of
    the user is a choice, and never is.
    """

    def __init__(self, name: str, overrides: Mapping[str, str]) -> None:
        """
        Lay the choices of the user over a theme.

        Args:
            name: Name of the theme, the default one when it is unknown.
            overrides: Rich style of each name set in ``[ui]``.

        """
        source = read_source()
        found = find_theme(name)
        self.name: str = found or str(source['default'])
        self.notice: str = '' if found else (
            f'Unknown theme "{ name }", { self.name } is used instead.'
            f' Themes: { ", ".join(source["themes"]) }.'
        )

        theme = source['themes'][self.name]
        self.title: str = theme['title']
        self.background: str = theme['background']
        self.bar: str = theme['bar']

        self.overrides: dict[str, str] = dict(overrides)
        self.colours: dict[str, str] = {
            **dict(chain.from_iterable(
                family.items() for family in source['senses'].values()
            )),
            **theme.get('senses', {}),
            **theme['roles'],
        }
        self.aliases: dict[str, str] = {
            alias: role
            for role, aliases in source['aliases'].items()
            for alias in aliases
        }
        self.labels: tuple[str, ...] = tuple(source['labels'])
        self.decorative: frozenset[str] = frozenset(source['decorative'])
        self.inks: tuple[str, ...] = tuple(source['ink'].values())
        self.styles: dict[tuple[str, str], Style] = {}

    def __iter__(self) -> Iterator[str]:
        """
        Go through every name a screen may ask for.

        A name only the user knows is one too: a series such as ``ao7``
        takes its colour that way.

        Returns:
            The names, without repetition.

        """
        return iter(dict.fromkeys(
            chain(self.colours, self.aliases, self.overrides),
        ))

    def __contains__(self, name: object) -> bool:
        """
        Tell whether a name has a style.

        Returns:
            True when a screen may ask for it.

        """
        return (
            name in self.colours
            or name in self.aliases
            or name in self.overrides
        )

    def style(self, name: str) -> Style:
        """
        Style of a name in a screen, never with a background.

        Args:
            name: A role, a sense or an alias.

        Returns:
            The colour of the text, readable on the theme's background.

        """
        return self.text_style(name, self.background)

    def bar_style(self, name: str) -> Style:
        """
        Style of a plain text in the status bar.

        Args:
            name: A role, a sense or an alias.

        Returns:
            The colour of the text, readable on the bar it is laid on.

        """
        return self.text_style(name, self.bar) + self.bar_fill

    @property
    def bar_fill(self) -> Style:
        """The empty parts of the status bar."""
        return Style(bgcolor=self.bar)

    def label(self, name: str) -> Style:
        """
        Style of a tag of the status bar, the only one with a background.

        It is written as a reverse video of swapped colours: the same on
        screen, and still a tag once ``NO_COLOR`` takes the colours away.

        Args:
            name: One of the ``labels``.

        Returns:
            The style of the tag.

        Raises:
            KeyError: The name is not the one of a tag.

        """
        if name not in self.labels:
            raise KeyError(name)

        tone = self.tone(name)
        back = tone.colour
        front = None
        if name in self.overrides:
            front, painted = self.split(Style.parse(self.overrides[name]))
            # A colour alone is the one of the tag, not of its text
            if painted is None:
                front = None

        return tone.attributes + Style(
            color=back,
            bgcolor=front or self.ink(back),
            reverse=True,
        )

    def ink(self, background: Color) -> Color:
        """
        Choose the text of a tag.

        Args:
            background: Colour of the tag.

        Returns:
            The most readable ink on it.

        """
        back = background.get_truecolor().hex
        return Color.parse(max(
            self.inks,
            key=lambda ink: DesignTheme.contrast_ratio(ink, back),
        ))

    def text_style(self, name: str, background: str) -> Style:
        """
        Style of a text on one of the two backgrounds of the theme.

        Args:
            name: A role, a sense or an alias.
            background: What the text is written on.

        Returns:
            The colour and the attributes of the text.

        """
        key = (name, background)
        if key not in self.styles:
            tone = self.tone(name)
            colour = tone.colour
            if not tone.chosen and name not in self.decorative:
                colour = Color.parse(
                    readable(colour.get_truecolor().hex, background),
                )
            self.styles[key] = tone.attributes + Style(color=colour)

        return self.styles[key]

    def tone(self, name: str) -> Tone:
        """
        Resolve a name, the user first, then the role it follows.

        Args:
            name: A role, a sense or an alias.

        Returns:
            Its colour and attributes, and whether the user chose them.

        """
        attributes = Style()
        if name in self.overrides:
            style = Style.parse(self.overrides[name])
            front, back = self.split(style)
            attributes = style.without_color + Style(reverse=False)
            colour = back or front
            if colour is not None:
                return Tone(colour, attributes, chosen=True)
            if name not in self.aliases and name not in self.colours:
                name = 'text'

        if name in self.aliases:
            followed = self.tone(self.aliases[name])
            return Tone(
                followed.colour,
                followed.attributes + attributes,
                followed.chosen,
            )

        return Tone(Color.parse(self.colours[name]), attributes, chosen=False)

    @staticmethod
    def split(style: Style) -> tuple[Color | None, Color | None]:
        """
        Tell the text of a style from its background, as they are seen.

        Args:
            style: A style of the user, in reverse video or not.

        Returns:
            The colour of the text, and the one of the background.

        """
        if style.reverse:
            return style.bgcolor, style.color
        return style.color, style.bgcolor


@cache
def current_theme() -> TerminalTheme:
    """
    Open the theme of the configuration, once.

    Returns:
        The chosen theme, with the ``[ui]`` of the user.

    """
    return TerminalTheme(DISPLAY_THEME, UI_CONFIG)
