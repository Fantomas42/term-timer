"""Tests for the decisions taken by a gesture on the cube."""
import unittest

from cubing_algs.algorithm import Algorithm
from cubing_algs.annotations import CubeOrientation
from cubing_algs.move import Move
from cubing_algs.transform.timing import untime_moves
from cubing_algs.transform.translate import translate_moves

from term_timer.engine.events import Verdict
from term_timer.engine.gesture import Decision
from term_timer.engine.gesture import GestureReader
from term_timer.orientation import get_orientation_moves

CONTINUE = Decision(Verdict.SAVE, closing=False)

QUIT = Decision(Verdict.SAVE, closing=True)

ZAP = Decision(Verdict.DISCARD, closing=False)

KEEP = Decision(Verdict.DISCARD, closing=True)


class TestGestureReader(unittest.TestCase):
    """The moves come one by one, as the cube reports them."""

    def setUp(self) -> None:
        """Hold the cube as it is reported."""
        self.hold('UF')

    def hold(self, orientation: CubeOrientation) -> None:
        """
        Start again with a cube held some way.

        Args:
            orientation: The faces on top and in front.

        """
        self.reader = GestureReader(
            translate_moves(get_orientation_moves(orientation)),
        )
        self.clock = 1000

    def read(self, moves: str, interval: int = 400) -> Decision | None:
        """
        Make moves, spaced by an interval.

        Args:
            moves: The moves.
            interval: Milliseconds between two of them.

        Returns:
            What the last one decides.

        """
        decision = None
        for move in moves.split():
            decision = self.reader.read(Move(f'{ move }@{ self.clock }'))
            self.clock += interval

        return decision

    def test_decisions(self) -> None:
        """Two moves undoing each other decide, by their face."""
        for expected, gestures in (
                # The outer faces, wide moves standing for theirs
                (CONTINUE, (
                    "F F'", "R R'", "U U'", "B B'", "L L'", "u u'",
                )),
                (QUIT, ("D D'", "D' D")),
                (ZAP, ("M M'", "S S'")),
                (KEEP, ("E E'",)),
                # What comes before the last two moves does not matter
                (CONTINUE, ("U U U'",)),
                (QUIT, ("D D D'", "R U R' U' D D'")),
        ):
            for moves in gestures:
                with self.subTest(moves):
                    self.hold('UF')
                    self.assertEqual(self.read(moves), expected)

    def test_none(self) -> None:
        """Nothing else is a gesture."""
        for moves in (
                'U', 'R U', 'U U', "x x'", "y y'",
                "R U R' U' R' F R2 U' R' U' R U R' F'",
        ):
            with self.subTest(moves):
                self.hold('UF')
                self.assertIsNone(self.read(moves))

    def test_slices_of_a_cube(self) -> None:
        """A cube reports a slice as the two faces around it."""
        for moves, expected in (
                ("R L' R' L", ZAP), ("F' B F B'", ZAP), ("U D' U' D", KEEP),
        ):
            with self.subTest(moves):
                self.hold('UF')
                first, second, third, fourth = moves.split()
                self.read(f'{ first } { second }', 10)
                self.clock += 380
                self.assertEqual(
                    self.read(f'{ third } { fourth }', 10), expected,
                )

    def test_fast_gesture(self) -> None:
        """Moves tightly timed are not taken for a double one."""
        self.assertEqual(self.read("D D'", 50), QUIT)

    def test_last_gesture(self) -> None:
        """A gesture may follow another one."""
        self.assertEqual(self.read("U U'"), CONTINUE)
        self.assertEqual(self.read("D D'"), QUIT)

    def test_held_upside_down(self) -> None:
        """The face is the one the solver sees."""
        for moves, expected in (("U U'", QUIT), ("D D'", CONTINUE)):
            with self.subTest(moves):
                self.hold('DF')
                self.assertEqual(self.read(moves), expected)
        self.assertEqual(
            self.reader.moves.transform(untime_moves),
            Algorithm.parse_moves("U U'"),
        )


if __name__ == '__main__':
    unittest.main()
