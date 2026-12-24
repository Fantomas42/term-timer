"""Tests for the lint of the screens."""
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from term_timer.interface.design.__main__ import main
from term_timer.interface.design.lint import EXEMPT
from term_timer.interface.design.lint import PACKAGE
from term_timer.interface.design.lint import RULES
from term_timer.interface.design.lint import ScreenLint

# For each rule, what is refused and what is not
SAMPLES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    'colour': (
        (
            "RED = '#ff5f5f'",
            "RED = 'bold #FF5F5F on #00000080'",
            "f(style='yellow')",
            "f(style='bold white on blue')",
            "f(style='good' if x else 'yellow')",
            "Text('x', 'yellow')",
            "line.stylize('color(12)')",
            "Style(color='yellow')",
            "Style.parse('rgb(1,2,3)')",
            "Color.parse('yellow')",
            'plot(color=45)',
            'plot(color=(0, 175, 255))',
            "a = f'[yellow]{ x }[/yellow]'",
            "a = '[bold yellow]x[/]'",
        ),
        (
            "a = 'solve #1234'",
            "f(style='bold good')",
            "f(style='underline')",
            'f(style=name)',
            'Style(color=colour, bgcolor=None)',
            "FACE = 'yellow'",
            "'''A docstring about #ff5f5f.'''",
            "items.append('yellow')",
        ),
    ),
    'style': (
        (
            "f(style='nope')",
            "frame(theme, 'T', [], 80, colour='nope')",
            "frame(theme, 'T', [], 80, dot='nope')",
            "theme.style('nope')",
            "theme.label('nope')",
            "named_style(theme, 'bold nope')",
            "paint(theme, 'x', ('y', 'nope'))",
            "paint(theme, ('y', 'good' if x else 'nope'))",
            "a = '[nope]x[/nope]'",
            "a = '[nope]x[/]'",
        ),
        (
            "paint(theme, 'nope', ('nope', 'step-oll'))",
            "a = '[session]x[/session] [b]y[/b] [good]z[/]'",
            "a = f'[{ name }]x[/{ name }]'",
            "a = '[COUNT] [-h] [a-z]'",
            'theme.style(name)',
        ),
    ),
    'code': (
        ("a = '\\x1b[2J'", "a = '\\a'", "a = f'\\r{ x }'", "a = '\\b' * 3"),
        ("ESCAPE = '\\x1b'", "a = 'x\\n'", r"a = re.compile(r'\bx\b')"),
    ),
    'write': (
        (
            "print('x')", "console.print('x')", 'self.console.print(x)',
            "console.input('?')", "sys.stdout.write('x')",
            'from sys import stdout', 'show = console.print',
        ),
        (
            'SCREEN.show(lines)', "sys.stderr.write('x')", 'print_it()',
            'self.print_step(x)', 'math.log(2)',
        ),
    ),
    'frame': (
        ("a = '─' * 3", "a = f'│ { x }'", "a = '╭'"),
        ("a = '— ██ ·'", "'''A frame: ╭──╮.'''", '# ───'),
    ),
    'import': (
        (
            'from rich.table import Table', 'import rich.panel',
            'from rich import table', 'import plotext as plt',
            'from plotext import show',
        ),
        ('from rich.text import Text', 'from .table import table'),
    ),
}


class TestRules(unittest.TestCase):
    """Each rule, on what it refuses and on what it does not."""

    lint = ScreenLint()

    def rules(self, source: str, name: str = 'interface/x.py') -> set[str]:
        """
        Check a piece of code.

        Returns:
            The rules it breaks.

        """
        return {one.rule for one in self.lint.check(name, source)}

    def test_samples(self) -> None:
        """What is wrong is refused for its reason, and nothing else is."""
        self.assertEqual(set(SAMPLES), RULES)
        for rule, (wrong, right) in SAMPLES.items():
            for source in wrong:
                with self.subTest(wrong=source):
                    self.assertEqual(self.rules(source), {rule})
            for source in right:
                with self.subTest(right=source):
                    self.assertEqual(self.rules(source), set())

    def test_place(self) -> None:
        """A violation is where it can be opened."""
        found, = self.lint.check('interface/x.py', "\n\na = '\\x1b[2J'\n")
        self.assertEqual(
            str(found),
            "interface/x.py:3: code: '\\x1b[', use the door",
        )

    def test_exemptions(self) -> None:
        """An exemption is for its rules only, and says why."""
        frame = "a = '─'"
        printed = "print('x')"
        self.assertEqual(
            self.rules(frame, 'interface/design/bricks/x.py'), set(),
        )
        self.assertEqual(
            self.rules(printed, 'interface/design/bricks/x.py'), {'write'},
        )
        self.assertEqual(self.rules(printed, 'banner.py'), {'write'})
        self.assertEqual(
            self.rules(printed, 'scripts/bluetooth_info.py'), set(),
        )
        for name, exemption in EXEMPT.items():
            self.assertTrue((PACKAGE / name).exists(), name)
            self.assertNotEqual(exemption.reason, '')


class TestRun(unittest.TestCase):
    """The whole package."""

    def test_messages(self) -> None:
        """Every violation is told, but the ones of what draws apart."""
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory)
            (package / 'new.py').write_text('print(1)\nprint(2)\n', 'utf-8')
            (package / 'tests').mkdir()
            (package / 'tests' / 'test_x.py').write_text(
                'print(1)\n', 'utf-8',
            )
            messages = ScreenLint(package).run()

        self.assertEqual(messages, [
            'new.py:1: write: print, use the door',
            'new.py:2: write: print, use the door',
        ])

    def test_package(self) -> None:
        """The code of the application holds, and the command says so."""
        with redirect_stderr(StringIO()) as error:
            code = main(['lint'])

        self.assertEqual((code, error.getvalue()), (0, ''))

    def test_command_fails(self) -> None:
        """The command fails when there is something to change."""
        with (
                redirect_stderr(StringIO()) as error,
                patch.object(ScreenLint, 'run', return_value=['x.py: y']),
        ):
            code = main(['lint'])

        self.assertEqual((code, error.getvalue()), (1, 'x.py: y\n'))


if __name__ == '__main__':
    unittest.main()
