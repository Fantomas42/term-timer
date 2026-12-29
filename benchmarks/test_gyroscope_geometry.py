"""Tests for the geometry of the benches, against the virtual cube."""
import unittest
from random import Random

from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube

from benchmarks.gyroscope_geometry import HOLDS
from benchmarks.gyroscope_geometry import held_after
from benchmarks.gyroscope_geometry import name_face
from benchmarks.gyroscope_geometry import reported_moves
from benchmarks.gyroscope_geometry import show_face
from term_timer.orientation import get_orientation_moves

MOVES = [*'RUFLDBMESrufldbxyz']


class TestGeometry(unittest.TestCase):
    """The geometry and the virtual cube tell the same story."""

    def test_holds(self) -> None:
        """There are 24 ways to hold a cube."""
        self.assertEqual(len(HOLDS), 24)

    def test_against_virtual_cube(self) -> None:
        """The state and the hold after any algorithm are the same."""
        random = Random(42)  # ruff: ignore[suspicious-non-cryptographic-random-usage]
        for hold in HOLDS:
            for _ in range(10):
                algorithm = ' '.join(
                    random.choice(MOVES) + random.choice(('', "'", '2'))
                    for _ in range(9)
                )
                with self.subTest(hold=hold, algorithm=algorithm):
                    held = VCube()
                    held.rotate(get_orientation_moves(hold))
                    held.rotate(parse_moves(algorithm))
                    alone = VCube()
                    alone.rotate(parse_moves(
                        ' '.join(reported_moves(algorithm, hold)),
                    ))

                    self.assertTrue(held.is_equal(alone, strict=False))
                    self.assertEqual(
                        held.state[4] + held.state[22],
                        held_after(algorithm, hold),
                    )

    def test_faces(self) -> None:
        """A face named by the cube is named back."""
        for hold in HOLDS:
            for move in ('R', "U'", 'F', "L'", 'D', 'B'):
                self.assertEqual(show_face(hold, name_face(hold, move)), move)
