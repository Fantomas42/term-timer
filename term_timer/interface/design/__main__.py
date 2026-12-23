"""
Command line of the design system of the terminal.

    python -m term_timer.interface.design colors
    python -m term_timer.interface.design colors --theme papier --color 16
    python -m term_timer.interface.design catalogue --width 60
    python -m term_timer.interface.design session
    python -m term_timer.interface.design lint
"""
import argparse
import asyncio
import sys
from typing import Final
from typing import Literal

from rich.console import Console
from rich.text import Text

from term_timer.config import DISPLAY_THEME
from term_timer.config import UI_CONFIG
from term_timer.interface.design.bricks.text import align
from term_timer.interface.design.bricks.text import flow
from term_timer.interface.design.bricks.text import paint
from term_timer.interface.design.catalogue import catalogue_page
from term_timer.interface.design.lint import ScreenLint
from term_timer.interface.design.screen import Screen
from term_timer.interface.design.screen import piped
from term_timer.interface.design.session import BLOCKS
from term_timer.interface.design.session import Demonstration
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

# The bricks are measured from this width on
MINIMUM_WIDTH: Final = 50


def titled(
        title: str,
        items: list[Text],
        width: int,
        name: str,
        theme: TerminalTheme,
) -> list[Text]:
    """
    Lay items out one after the other, in the column next to a title.

    Returns:
        The lines, none wider than asked.

    """
    head = paint(theme, (title, name))

    return [
        Text.assemble(align(Text() if index else head, TITLE_WIDTH), line)
        for index, line in enumerate(flow(items, width - TITLE_WIDTH, gap=2))
    ]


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
            titled(role, [Text(ROLE_NOTES[role], theme.style(role))],
                 width, role, theme),
        )
    lines.append(Text())

    # The spaces of the bar are part of it, so that it reads as a whole
    tags = [Text(f' { key.upper() } ', theme.label(key))
            for key in theme.labels]
    tags.append(Text(' plain text ', theme.bar_style('text')))
    lines.extend((*titled('status bar', tags, width, 'dim', theme), Text()))

    for role, aliases in source['aliases'].items():
        lines.extend(
            titled(f'like { role }', names(aliases), width, 'dim', theme),
        )
    lines.append(Text())

    for family, senses in source['senses'].items():
        lines.extend(titled(family, names(list(senses)), width, 'dim', theme))

    if theme.overrides:
        lines.append(Text())
        lines.extend(
            titled('set in [ui]', names(list(theme.overrides)),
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


def lint() -> int:
    """
    Check the code of the screens.

    Returns:
        The process exit code, 1 when something has to be changed.

    """
    messages = ScreenLint().run()
    for message in messages:
        sys.stderr.write(f'{ message }\n')

    return 1 if messages else 0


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
    pages = [
        commands.add_parser(name, help=text)
        for name, text in (
            ('colors', 'every name, in its colour'),
            ('catalogue', 'every brick, with made up data'),
        )
    ]
    for page in pages:
        page.add_argument(
            '--theme', default=DISPLAY_THEME,
            help=f'one of { ", ".join(theme_titles()) }',
        )
        page.add_argument(
            '--color', choices=(*COLOR_SYSTEMS, NO_COLOR),
            help='colours to do with, those of the terminal by default',
        )
        page.add_argument(
            '--width', type=int,
            help='columns to fill, those of the terminal by default',
        )
    commands.add_parser(
        'lint', help='what goes round the design system, in the code',
    )
    session = commands.add_parser(
        'session', help='a made up session, its status bar pinned',
    )
    session.add_argument(
        '--lines', type=int, default=20 * BLOCKS,
        help='lines written above what lives',
    )
    session.add_argument(
        '--pause', type=float, default=2.0, help='seconds of each solve',
    )
    session.add_argument(
        '--stay', type=float, default=60.0, help='seconds left at the end',
    )
    session.add_argument(
        '--crash', action='store_true', help='fail half way',
    )
    arguments = parser.parse_args(argv)
    if arguments.command == 'lint':
        return lint()
    if arguments.command == 'session':
        return asyncio.run(Demonstration(
            arguments.lines, arguments.pause, arguments.stay,
            crash=arguments.crash,
        ).run())

    if arguments.width is not None and arguments.width < MINIMUM_WIDTH:
        parser.error(f'--width: { MINIMUM_WIDTH } columns at least')

    theme = TerminalTheme(arguments.theme, UI_CONFIG)
    if theme.notice:
        sys.stderr.write(f'{ theme.notice }\n')

    screen = Screen(page_console(arguments.color))
    draw = catalogue_page if arguments.command == 'catalogue' else color_page
    with piped():
        screen.show(draw(theme, arguments.width or screen.width))

    return 0


if __name__ == '__main__':
    sys.exit(main())
