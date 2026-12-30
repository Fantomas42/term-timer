"""Tests for the builder of the case databases."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import patch

from term_timer.methods.masks import build as build_module
from term_timer.methods.masks.build import compute_masks
from term_timer.methods.masks.build import format_cases
from term_timer.methods.masks.build import main

SUNE = "R U R' U R U2 R'"

SOURCE: dict[str, Any] = {
    'OLL 27': {'type': 'OLL', 'main': [SUNE]},
    'OLL 26': {'type': 'OLL', 'main': ["R U2 R' U' R U' R'"]},
    'PLL Ua': {'type': 'PLL', 'main': ["R U' R U R U R U' R' U' R2"]},
    'F2L 01': {'type': 'F2L', 'main': ["U R U' R'"]},
    'AF2L 01': {'type': 'AF2L', 'main': ["U R U' R'"]},
}


class TestComputeMasks(unittest.TestCase):
    """The masks of a case, seen from every side."""

    def test_like_the_database(self) -> None:
        """A case is known by the codes the database shipped has."""
        database = json.loads(
            (Path(build_module.__file__).parent / 'oll.json').read_text(
                encoding='utf-8',
            ),
        )

        self.assertEqual(
            set(compute_masks('27', SUNE, 'OLL')), set(database['27']),
        )

    def test_orientations(self) -> None:
        """A case is seen from its four sides, each of them once."""
        masks = compute_masks('27', SUNE, 'OLL')

        self.assertCountEqual(
            [move for moves in masks.values() for move in moves],
            ['', 'y', "y'", 'y2'],
        )

    def test_pairs(self) -> None:
        """A pair is seen for each slot, side and AUF."""
        masks = compute_masks('01', "U R U' R'", 'F2L')

        self.assertEqual(sum(map(len, masks.values())), 4 * 4 * 4)

    def test_advanced_pairs(self) -> None:
        """The advanced pairs have no mask."""
        self.assertEqual(compute_masks('01', "U R U' R'", 'AF2L'), {})

    def test_debug(self) -> None:
        """Asked to, the builder shows the cube from each side."""
        with redirect_stdout(io.StringIO()) as output:
            compute_masks('27', SUNE, 'OLL', debug=True)

        self.assertEqual(output.getvalue().count('27: '), 4)


class TestFormatCases(unittest.TestCase):
    """The cases of a mode."""

    def test_skip(self) -> None:
        """Several cases come with the one that is already solved."""
        cases = {
            name: info for name, info in SOURCE.items()
            if info['type'] == 'OLL'
        }

        self.assertEqual(set(format_cases(cases, 'OLL')), {'26', '27', 'SKIP'})

    def test_single(self) -> None:
        """A case alone comes alone."""
        cases = {'OLL 27': SOURCE['OLL 27']}

        self.assertEqual(set(format_cases(cases, 'OLL')), {'27'})


class TestMain(unittest.TestCase):
    """The command, writing in a directory of its own."""

    def setUp(self) -> None:
        """Keep the database shipped out of reach."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.source = self.directory / 'source.txt'
        self.source.write_text(json.dumps(SOURCE), encoding='utf-8')

        patcher = patch.object(
            build_module, '__file__', str(self.directory / 'build.py'),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, *options: str) -> str:
        """
        Run the command on the source of the test.

        Returns:
            What it printed.

        """
        with patch('sys.argv', ['build', str(self.source), *options]), \
                redirect_stdout(io.StringIO()) as output:
            main()

        return output.getvalue()

    @property
    def written(self) -> set[str]:
        """The databases written."""
        return {path.name for path in self.directory.glob('*.json')}

    def test_all(self) -> None:
        """Every mode is written, each in its file."""
        self.run_main()

        self.assertEqual(
            self.written, {'oll.json', 'pll.json', 'f2l.json', 'af2l.json'},
        )
        content = json.loads(
            (self.directory / 'pll.json').read_text(encoding='utf-8'),
        )
        self.assertEqual(set(content), {'Ua'})

    def test_mode(self) -> None:
        """A mode can be built alone."""
        self.assertIn('2 cases', self.run_main('-m', 'oll'))
        self.assertEqual(self.written, {'oll.json'})

    def test_unknown_mode(self) -> None:
        """A mode that does not exist builds nothing."""
        self.assertEqual(self.run_main('-m', 'zz'), '')
        self.assertEqual(self.written, set())

    def test_case(self) -> None:
        """A case is shown, and written nowhere."""
        output = self.run_main('-m', 'oll', '-c', '27')

        self.assertIn('1 cases', output)
        self.assertIn("{'27':", output)
        self.assertEqual(self.written, set())
