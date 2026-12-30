"""Tests for the design system of the terminal: its colours and themes."""
import json
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from rich.color import Color
from rich.console import Console
from rich.text import Text

from term_timer.interface.design.__main__ import color_page
from term_timer.interface.design.__main__ import main
from term_timer.interface.design.theme import MINIMUM_CONTRAST
from term_timer.interface.design.theme import ROLES
from term_timer.interface.design.theme import THEME_FILE
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.design.theme import find_theme
from term_timer.interface.design.theme import read_source
from term_timer.interface.design.theme import readable
from term_timer.interface.design.theme import theme_titles
from term_timer.server.design import DesignTheme

# The styles before there were themes, whose names are the keys of [ui] in
# the files of the users: never regenerate this file from the code
FORMER_STYLES = Path(__file__).parent / 'replays' / 'former_styles.json'

NEW_KEYS = {
    'accent', 'bad', 'dim', 'text', 'link', 'line', 'faint', 'solve',
    'step-cross', 'step-f2l', 'step-f2l-even', 'step-oll', 'step-pll',
    'battle', 'next-move',
}

THEMES = ('nuit', 'dracula', 'papier')


def text_colour(theme: TerminalTheme, name: str) -> str:
    """
    Colour a name takes in a screen.

    Returns:
        The colour, as #rrggbb.

    """
    color = theme.style(name).color
    assert color is not None  # ruff: ignore[assert]
    return color.get_truecolor().hex


class TestNames(unittest.TestCase):
    """The names a user may have written in ``[ui]``."""

    def test_every_name_is_kept(self) -> None:
        """No former name is lost, the new ones being the expected ones."""
        former = set(json.loads(FORMER_STYLES.read_text('utf-8')))
        names = set(TerminalTheme('', {}))

        self.assertEqual(len(former), 157)
        self.assertEqual(names - former, NEW_KEYS)
        self.assertEqual(former - names, set())


class TestThemes(unittest.TestCase):
    """What the three themes promise."""

    def test_source(self) -> None:
        """Each theme gives its nine roles, and only names that exist."""
        source = read_source()
        senses = {
            name for family in source['senses'].values() for name in family
        }
        aliases = [
            name for names in source['aliases'].values() for name in names
        ]

        self.assertEqual(tuple(theme_titles()), THEMES)
        self.assertEqual(len(aliases), len(set(aliases)))
        self.assertFalse(senses & set(aliases))
        self.assertFalse(set(ROLES) & (senses | set(aliases)))
        self.assertLessEqual(set(source['aliases']), set(ROLES))
        for name, theme in source['themes'].items():
            with self.subTest(theme=name):
                self.assertEqual(set(theme['roles']), set(ROLES))
                self.assertLessEqual(set(theme.get('senses', {})), senses)

    def test_contrast(self) -> None:
        """Every text can be read, in a screen and in the bar."""
        for key in THEMES:
            theme = TerminalTheme(key, {})
            for name in set(theme) - theme.decorative:
                with self.subTest(theme=key, name=name):
                    self.assertGreaterEqual(
                        DesignTheme.contrast_ratio(
                            text_colour(theme, name), theme.background,
                        ),
                        MINIMUM_CONTRAST,
                    )
                    color = theme.bar_style(name).color
                    assert color is not None  # ruff: ignore[assert]
                    self.assertGreaterEqual(
                        DesignTheme.contrast_ratio(
                            color.get_truecolor().hex, theme.bar,
                        ),
                        MINIMUM_CONTRAST,
                    )

    def test_next_move(self) -> None:
        """The most read of all stands out, as the accent where it did."""
        nuit = TerminalTheme('nuit', {})
        self.assertGreaterEqual(
            DesignTheme.contrast_ratio(
                text_colour(nuit, 'next-move'), nuit.background,
            ), 7,
        )
        for key in ('dracula', 'papier'):
            with self.subTest(theme=key):
                theme = TerminalTheme(key, {})
                self.assertEqual(
                    text_colour(theme, 'next-move'),
                    text_colour(theme, 'accent'),
                )

    def test_label_contrast(self) -> None:
        """Every tag can be read, whatever the theme."""
        for key in THEMES:
            theme = TerminalTheme(key, {})
            for name in theme.labels:
                with self.subTest(theme=key, name=name):
                    style = theme.label(name)
                    assert style.color is not None  # ruff: ignore[assert]
                    assert style.bgcolor is not None  # ruff: ignore[assert]
                    self.assertGreaterEqual(
                        DesignTheme.contrast_ratio(
                            style.color.get_truecolor().hex,
                            style.bgcolor.get_truecolor().hex,
                        ),
                        MINIMUM_CONTRAST,
                    )

    def test_no_background(self) -> None:
        """No name paints a background in a screen."""
        for key in THEMES:
            theme = TerminalTheme(key, {})
            for name in theme:
                with self.subTest(theme=key, name=name):
                    self.assertIsNone(theme.style(name).bgcolor)

    def test_missing_sense(self) -> None:
        """A sense a theme leaves out is the one of Nuit, made readable."""
        nuit = TerminalTheme('nuit', {})
        papier = TerminalTheme('papier', {})

        self.assertEqual(text_colour(nuit, 'ao5'), '#00ffff')
        self.assertEqual(
            text_colour(papier, 'ao5'),
            readable('#00FFFF', papier.background),
        )
        self.assertEqual(
            text_colour(TerminalTheme('dracula', {}), 'ao5'), '#8be9fd',
        )

    def test_decorative(self) -> None:
        """Rules and scales keep their colour, however faint."""
        papier = TerminalTheme('papier', {})

        self.assertEqual(text_colour(papier, 'faint'), '#c9cad2')
        self.assertEqual(text_colour(papier, 'punchcard-1'), '#c3d9ee')

    def test_readable(self) -> None:
        """A colour already readable is left as it is."""
        self.assertEqual(readable('#00FF00', '#000000'), '#00ff00')
        self.assertEqual(readable('#0000FF', '#FFFFFF'), '#0000ff')

    def test_unknown_name(self) -> None:
        """A name nobody knows is refused, not drawn without a colour."""
        theme = TerminalTheme('', {})

        self.assertNotIn('nope', theme)
        with self.assertRaises(KeyError):
            theme.style('nope')
        with self.assertRaises(KeyError):
            theme.label('ao5')

    def test_contrast_out_of_reach(self) -> None:
        """A contrast nothing reaches is approached as much as it can."""
        with patch(
                'term_timer.interface.design.theme.MINIMUM_CONTRAST', 22,
        ):
            self.assertEqual(readable('#123456', '#000000'), '#ffffff')
            self.assertEqual(readable('#123456', '#ffffff'), '#000000')


class TestChoice(unittest.TestCase):
    """The theme the configuration names."""

    def test_find(self) -> None:
        """A name is found in any case, nothing meaning the default."""
        self.assertEqual(find_theme(''), 'nuit')
        self.assertEqual(find_theme(' Papier '), 'papier')
        self.assertIsNone(find_theme('solarized'))

    def test_unknown(self) -> None:
        """An unknown theme falls back on Nuit, and says so."""
        theme = TerminalTheme('solarized', {})

        self.assertEqual(theme.name, 'nuit')
        self.assertIn('solarized', theme.notice)
        self.assertIn('papier', theme.notice)
        for name in ('', *THEMES):
            with self.subTest(name=name):
                self.assertEqual(TerminalTheme(name, {}).notice, '')


class TestOverrides(unittest.TestCase):
    """The [ui] of the user, laid over the theme."""

    def test_background_in_a_screen(self) -> None:
        """A background becomes the colour of the text."""
        theme = TerminalTheme('', {'scramble': 'black on #ffd23f'})

        self.assertEqual(text_colour(theme, 'scramble'), '#ffd23f')
        self.assertIsNone(theme.style('scramble').bgcolor)
        self.assertEqual(
            theme.bar_style('scramble').bgcolor, Color.parse(theme.bar),
        )

    def test_background_in_a_label(self) -> None:
        """A tag keeps the style as it is written, background included."""
        theme = TerminalTheme('', {'daily': 'bold white on #7a3ff2'})
        style = theme.label('daily')

        self.assertEqual(text_colour(theme, 'daily'), '#7a3ff2')
        self.assertTrue(style.reverse)
        self.assertTrue(style.bold)
        self.assertEqual(style.color, Color.parse('#7a3ff2'))
        self.assertEqual(style.bgcolor, Color.parse('white'))

    def test_text_alone_in_a_label(self) -> None:
        """A colour alone is the one of the tag, its text staying readable."""
        for ui, name in (
                ({'daily': '#ffd23f'}, 'daily'),
                ({'caution': '#ffd23f'}, 'caution'),
                ({'accent': '#ffd23f'}, 'solve'),
        ):
            with self.subTest(ui=ui):
                style = TerminalTheme('', ui).label(name)

                self.assertEqual(style.color, Color.parse('#ffd23f'))
                self.assertEqual(style.bgcolor, Color.parse('#080808'))

    def test_never_corrected(self) -> None:
        """A colour that cannot be read is a choice, for its aliases too."""
        theme = TerminalTheme('papier', {'ao5': '#ffffaa', 'good': '#eeffee'})

        self.assertEqual(text_colour(theme, 'ao5'), '#ffffaa')
        self.assertEqual(text_colour(theme, 'success'), '#eeffee')

    def test_role_and_alias(self) -> None:
        """A role changes its aliases, an alias only itself."""
        theme = TerminalTheme('', {'good': '#00c2a8', 'best': '#ff5faf'})

        self.assertEqual(text_colour(theme, 'good'), '#00c2a8')
        self.assertEqual(text_colour(theme, 'success'), '#00c2a8')
        self.assertEqual(text_colour(theme, 'best'), '#ff5faf')

    def test_attributes(self) -> None:
        """An attribute alone is added to the colour of the theme."""
        theme = TerminalTheme('', {'ao5': 'italic', 'success': 'underline'})

        self.assertEqual(text_colour(theme, 'ao5'), '#00ffff')
        self.assertTrue(theme.style('ao5').italic)
        self.assertEqual(text_colour(theme, 'success'), '#00d700')
        self.assertTrue(theme.style('success').underline)

    def test_reverse(self) -> None:
        """A reverse video paints no background in a screen either."""
        theme = TerminalTheme('', {'ao5': 'reverse #ff5faf'})

        self.assertEqual(text_colour(theme, 'ao5'), '#ff5faf')
        self.assertFalse(theme.style('ao5').reverse)
        self.assertIsNone(theme.style('ao5').bgcolor)

    def test_own_name(self) -> None:
        """A name only the user knows has a style, like a series."""
        theme = TerminalTheme('', {'ao7': '#ff5faf', 'ao9': 'bold'})

        self.assertIn('ao7', theme)
        self.assertEqual(text_colour(theme, 'ao7'), '#ff5faf')
        self.assertEqual(
            text_colour(theme, 'ao9'), text_colour(theme, 'text'),
        )


class TestColorPage(unittest.TestCase):
    """The page showing every colour."""

    def test_widths(self) -> None:
        """No line is wider than the screen, and no name is missing."""
        for key in THEMES:
            theme = TerminalTheme(key, {'accent': '#00c2a8', 'ao7': 'red'})
            for width in range(50, 161):
                lines = color_page(theme, width)
                self.assertLessEqual(
                    max(line.cell_len for line in lines), width,
                )
                words = ' '.join(line.plain for line in lines).split()
                self.assertLessEqual(set(theme), set(words))

    def test_unknown_theme(self) -> None:
        """An unknown theme is told on the error output."""
        with (
            redirect_stderr(StringIO()) as error,
            redirect_stdout(StringIO()) as output,
        ):
            self.assertEqual(main(['colors', '--theme', 'nope']), 0)

        self.assertIn('nope', error.getvalue())
        self.assertNotIn('nope', output.getvalue())
        self.assertIn('Nuit', output.getvalue())
        self.assertNotIn('\x1b', output.getvalue())

    def test_label_without_colours(self) -> None:
        """A tag is still one once the colours are gone."""
        output = StringIO()
        console = Console(
            file=output, force_terminal=True, no_color=True,
            color_system='truecolor', highlighter=None,
        )
        console.print(Text(' DAILY ', TerminalTheme('', {}).label('daily')))

        self.assertEqual(output.getvalue(), '\x1b[7m DAILY \x1b[0m\n')


class TestColorModes(unittest.TestCase):
    """
    The page in each colour mode, each in a process of its own.

    Rich keeps the codes of a style from the first mode it was drawn in.
    """

    def setUp(self) -> None:
        """Write a configuration to run with."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = Path(directory.name) / 'config.toml'
        self.config.write_text(
            '[display]\ntheme = "Papier"\n\n[ui]\nao5 = "#ff5faf"\n', 'utf-8',
        )

    def page(self, *arguments: str) -> str:
        """
        Run the command line of the design system.

        Returns:
            What it writes.

        """
        environment = {
            name: value for name, value in os.environ.items()
            if name not in {'NO_COLOR', 'FORCE_COLOR'}
        }
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, '-m', 'term_timer.interface.design', 'colors',
             *arguments],
            capture_output=True,
            check=True,
            text=True,
            encoding='utf-8',
            env={
                **environment,
                'TERM_TIMER_CONFIG': str(self.config),
                'PYTHONIOENCODING': 'utf-8',
            },
        ).stdout

    def test_modes(self) -> None:
        """Each mode writes its own codes, the configuration being followed."""
        page = self.page('--color', 'full')
        self.assertTrue(page.startswith('\x1b[38;2;16;17;22mPapier'))
        self.assertIn('\x1b[38;2;255;95;175mao5', page)
        self.assertNotIn('\x1b[38;5;', page)

        page = self.page('--color', '256')
        self.assertIn('\x1b[38;5;', page)
        self.assertNotIn('\x1b[38;2;', page)

        page = self.page('--color', '16')
        self.assertIn('\x1b[', page)
        self.assertNotIn('\x1b[38;', page)

        page = self.page('--color', 'none', '--theme', 'dracula')
        self.assertTrue(page.startswith('Dracula'))
        self.assertNotIn('\x1b[', page)


class TestPackage(unittest.TestCase):
    """The colours travel with the package."""

    def test_theme_is_shipped(self) -> None:
        """The declared package data hold theme.toml."""
        package = THEME_FILE.parents[2]
        project = package.parent / 'pyproject.toml'
        patterns = tomllib.loads(
            project.read_text('utf-8'),
        )['tool']['setuptools']['package-data']['term_timer']

        shipped = {
            path for pattern in patterns for path in package.glob(pattern)
        }

        self.assertIn(THEME_FILE, shipped)
        self.assertTrue((THEME_FILE.parent / '__init__.py').exists())
