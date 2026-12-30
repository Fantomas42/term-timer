"""Tests for the decisions taken by a gesture on the cube."""
import json
import unittest

from cubing_algs.algorithm import Algorithm
from cubing_algs.annotations import CubeOrientation
from cubing_algs.move import Move
from cubing_algs.transform.timing import untime_moves
from cubing_algs.transform.translate import translate_moves

from term_timer.bluetooth.gyroscope import HoldTracker
from term_timer.engine.events import Verdict
from term_timer.engine.gesture import Decision
from term_timer.engine.gesture import GestureReader
from term_timer.orientation import get_orientation_moves
from term_timer.tests.test_gyroscope import SESSION
from term_timer.tests.test_gyroscope import THRESHOLD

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

    def test_moves_merged(self) -> None:
        """Two quarters of a layer are one move, which decides nothing."""
        self.assertIsNone(self.read('R R', interval=50))


if __name__ == '__main__':
    unittest.main()


class TestFlip(unittest.TestCase):
    """The cube turned upside down and back, whatever the way."""

    @staticmethod
    def flip(turns: str, move: int | None = None) -> list[Decision | None]:
        """
        Go through holds, from DF.

        Args:
            turns: The holds, with their dates in milliseconds.
            move: Rank of the hold after which a face is turned.

        Returns:
            What each of them decides.

        """
        reader = GestureReader(
            translate_moves(get_orientation_moves('DF')), hold='DF',
        )
        decisions = []
        for rank, turn in enumerate(turns.split()):
            hold, date = turn.split('@')
            decisions.append(reader.turn(hold, int(date) * 1_000_000))
            if rank == move:
                reader.read(Move(f'R@{ date }'))

        return decisions

    def test_flips(self) -> None:
        """Back at once, it saves and goes on."""
        for turns in (
                'UB@100000 DF@100700',
                'BD@100000 UB@100200 FU@100500 DF@100900',
        ):
            with self.subTest(turns):
                *before, last = self.flip(turns)
                self.assertEqual(last, CONTINUE)
                self.assertFalse(any(before))

    def test_nothing(self) -> None:
        """A cube looked at, tilted, turned or put down decides nothing."""
        for turns in (
                'UB@100000 DF@102100', 'UB@100000 DR@100500',
                'DR@100000 DF@100300', 'RF@100000 DF@100300', 'UB@100000',
        ):
            with self.subTest(turns):
                self.assertFalse(any(self.flip(turns)))

    def test_moves_between(self) -> None:
        """A face turned meanwhile makes it something else."""
        self.assertFalse(any(self.flip('UB@100000 DF@100700', move=0)))

    def test_recorded_session(self) -> None:
        """Out of the whole session, only the flips asked for are ones."""
        tracker = HoldTracker('DF', THRESHOLD)
        reader = GestureReader(
            translate_moves(get_orientation_moves('DF')), hold='DF',
        )
        cue, found = '', []
        for line in SESSION.read_text('utf-8').splitlines():
            entry = json.loads(line)
            if entry['event'] == 'cue':
                cue = entry['id']
            elif entry['event'] == 'move':
                del reader.holds[:-1]
            elif entry['event'] == 'gyro':
                turns = tracker.take(entry['quaternion'], entry['clock'])
                if turns and reader.turn(tracker.hold, turns[-1].clock):
                    found.append(cue)

        self.assertEqual(found, ['F-flip-1', 'F-flip-2', 'F-flip-3'])
