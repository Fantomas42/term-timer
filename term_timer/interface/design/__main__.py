"""
Command line of the design system of the terminal.

    python -m term_timer.interface.design colors
    python -m term_timer.interface.design colors --theme papier --color 16
"""
import argparse
import sys
from typing import Final
from typing import Literal

from rich.console import Console
from rich.text import Text

from term_timer.config import DISPLAY_THEME
from term_timer.config import UI_CONFIG
from term_timer.interface.design.theme import ROLES
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.design.theme import read_source
from term_timer.interface.design.theme import theme_titles

ColorSystem = Literal['standard', '256', 'truecolor']

COLOR_SYSTEMS: Final[dict[str, ColorSystem]] = {
    '16': 'standard',
    '256': '256',
    'full': 'truecolor',
}

NO_COLOR: Final = 'none'

ROLE_NOTES: Final = {
    'accent': 'what is under way',
    'good': 'done, better, within the norm',
    'caution': 'to keep an eye on',
    'bad': 'missed, lost, late',
    'dim': 'labels, units, context',
    'text': 'the value one comes to read',
    'link': 'what can be opened or run',
    'line': '──── frames, axes',
    'faint': '──── rules of the tables',
}

TITLE_WIDTH: Final = 16


def flow(title: str, items: list[Text], width: int, title_style: str,
         theme: TerminalTheme) -> list[Text]:
    """
    Lay items out one after the other, in the column next to a title.

    Returns:
        The lines, none wider than asked.

    """
    lines: list[Text] = []
    line = Text(title.ljust(TITLE_WIDTH), theme.style(title_style))
    for item in items:
        gap = 0 if line.cell_len == TITLE_WIDTH else 2
        if gap and line.cell_len + gap + item.cell_len > width:
            lines.append(line)
            line = Text(' ' * TITLE_WIDTH)
            gap = 0
        line = Text.assemble(line, ' ' * gap, item)

    return [*lines, line]


def color_page(theme: TerminalTheme, width: int) -> list[Text]:
    """
    Show every name of a theme in its colour.

    Args:
        theme: The theme, with the choices of the user.
        width: Columns available.

    Returns:
        The lines of the page, none wider than asked.

    """
    def names(keys: list[str]) -> list[Text]:
        return [Text(key, theme.style(key)) for key in keys]

    source = read_source()
    lines = [Text(theme.title, theme.style('text')), Text()]

    for role in ROLES:
        lines.extend(
            flow(role, [Text(ROLE_NOTES[role], theme.style(role))],
                 width, role, theme),
        )
    lines.append(Text())

    # The spaces of the bar are part of it, so that it reads as a whole
    tags = [Text(f' { key.upper() } ', theme.label(key))
            for key in theme.labels]
    tags.append(Text(' plain text ', theme.bar_style('text')))
    lines.extend((*flow('status bar', tags, width, 'dim', theme), Text()))

    for role, aliases in source['aliases'].items():
        lines.extend(
            flow(f'like { role }', names(aliases), width, 'dim', theme),
        )
    lines.append(Text())

    for family, senses in source['senses'].items():
        lines.extend(flow(family, names(list(senses)), width, 'dim', theme))

    if theme.overrides:
        lines.append(Text())
        lines.extend(
            flow('set in [ui]', names(list(theme.overrides)),
                 width, 'dim', theme),
        )

    return lines


def page_console(color: str | None) -> Console:
    """
    Open the console of a page in a given colour mode.

    Args:
        color: A colour mode, None to do as the terminal does.

    Returns:
        The console.

    """
    if color is None:
        return Console(highlighter=None)
    if color == NO_COLOR:
        return Console(highlighter=None, no_color=True)

    return Console(
        highlighter=None,
        color_system=COLOR_SYSTEMS[color],
        force_terminal=True,
        no_color=False,
    )


def main(argv: list[str] | None = None) -> int:
    """
    Parse the command line and run the command.

    Returns:
        The process exit code.

    """
    parser = argparse.ArgumentParser(
        prog='python -m term_timer.interface.design',
    )
    commands = parser.add_subparsers(dest='command', required=True)
    colors = commands.add_parser('colors', help='every name, in its colour')
    colors.add_argument(
        '--theme', default=DISPLAY_THEME,
        help=f'one of { ", ".join(theme_titles()) }',
    )
    colors.add_argument(
        '--color', choices=(*COLOR_SYSTEMS, NO_COLOR),
        help='colours to do with, those of the terminal by default',
    )
    arguments = parser.parse_args(argv)

    theme = TerminalTheme(arguments.theme, UI_CONFIG)
    if theme.notice:
        sys.stderr.write(f'{ theme.notice }\n')

    console = page_console(arguments.color)
    for line in color_page(theme, console.width):
        console.print(line, soft_wrap=True)

    return 0


if __name__ == '__main__':
    sys.exit(main())
