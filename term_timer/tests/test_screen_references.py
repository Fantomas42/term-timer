"""Tests comparing each screen to the way it was drawn when last read."""
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar
from typing import Final

import term_timer.interface.screens
from term_timer.tests.screen_references import COMMAND
from term_timer.tests.screen_references import REFERENCES
from term_timer.tests.screen_references import write_apart

# Screens making use of all the columns there are, the others being compact
WIDE: Final = frozenset({
    'attempts', 'battle', 'cases', 'daily', 'detail', 'doctor', 'findings',
    'listing', 'reconstruction', 'solve_graphs', 'stats', 'trend',
})


def read_references(directory: Path) -> dict[str, str]:
    """
    Read the references of a directory.

    Returns:
        Their contents, by their names.

    """
    return {
        path.stem: path.read_text(encoding='utf-8')
        for path in sorted(directory.glob('*.txt'))
    }


class TestScreenReferences(unittest.TestCase):
    """The layout of a screen only changes on purpose."""

    maxDiff = None

    drawn: ClassVar[dict[str, str]]
    expected: ClassVar[dict[str, str]]

    @classmethod
    def setUpClass(cls) -> None:
        """Draw every screen once."""
        with TemporaryDirectory() as made:
            write_apart(Path(made))
            cls.drawn = read_references(Path(made))
        cls.expected = read_references(REFERENCES)

    def test_drawings(self) -> None:
        """Each screen is drawn as its reference."""
        for name in self.drawn.keys() & self.expected.keys():
            with self.subTest(name):
                self.assertEqual(
                    self.expected[name].splitlines(),
                    self.drawn[name].splitlines(),
                    f'wanted? { COMMAND }, then read the diff',
                )

    def test_files(self) -> None:
        """A reference is neither missing nor left behind."""
        self.assertEqual(sorted(self.drawn), sorted(self.expected), COMMAND)

    def test_every_screen(self) -> None:
        """A new screen has a reference too, named after its module."""
        modules = {
            path.stem
            for directory in term_timer.interface.screens.__path__
            for path in Path(directory).glob('*.py')
            if path.stem != '__init__'
        }
        self.assertEqual(
            modules, {name.partition('-')[0] for name in self.expected},
        )

    def test_compact(self) -> None:
        """A screen has nothing to gain past 100 columns, or is a wide one."""
        for name, content in self.drawn.items():
            if name.partition('-')[0] in WIDE:
                continue
            drawings = dict(re.findall(
                r'^=== (\d+) columns\n(.*?)(?=^===)', content,
                re.MULTILINE | re.DOTALL,
            ))
            with self.subTest(name):
                self.assertEqual(drawings['100'], drawings['140'])


if __name__ == '__main__':
    unittest.main()
