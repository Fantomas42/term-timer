"""Tests for the session measuring the gyroscope, on a simulated cube."""
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from typing import override
from unittest.mock import patch

from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube

from benchmarks.gyroscope_capture import follow_scramble
from benchmarks.gyroscope_capture import scrambled_states
from benchmarks.gyroscope_cues import BLOCKS
from benchmarks.gyroscope_cues import CUES
from benchmarks.gyroscope_cues import RESERVED
from benchmarks.gyroscope_geometry import reported_moves
from benchmarks.gyroscope_hand import FAULTS
from benchmarks.gyroscope_hand import Hand
from benchmarks.gyroscope_hand import simulate
from benchmarks.gyroscope_holds import DETECTORS
from benchmarks.gyroscope_holds import compare
from benchmarks.gyroscope_holds import judge_session
from benchmarks.gyroscope_holds import read_session


def forgetful(
        face: Callable[[Hand, str], None],
) -> Callable[[Hand, str], None]:
    """
    Make a cube that forgets to tell one of its moves.

    Args:
        face: What turns a face.

    Returns:
        The same thing, the link being deaf once.

    """
    def turn(hand: Hand, move: str) -> None:
        """Turn a face, the tenth time in silence."""
        link = hand.link
        if len(hand.moves) == 10 and hand.serial < 20:
            hand.link = None
        face(hand, move)
        hand.link = link

    return turn


class TestCues(unittest.TestCase):
    """What is asked for is what was agreed."""

    def test_counts(self) -> None:
        """Each block has its cues, and each of them its own name."""
        self.assertEqual(
            [len(block.cues) for block in BLOCKS], [2, 18, 12, 12, 6, 9, 5],
        )
        self.assertEqual(len(CUES), 64 + 3)

    def test_reserved(self) -> None:
        """What is kept aside exists, and every block has some but one."""
        self.assertLessEqual(RESERVED, set(CUES))
        for block in BLOCKS[1:]:
            self.assertTrue(any(cue.reserved for cue in block.cues))


class TestScramble(unittest.TestCase):
    """A scramble is followed, and its mistakes told."""

    @staticmethod
    def follow(*moves: str) -> tuple[str | None, str]:
        """
        Turn a cube held yellow above.

        Args:
            moves: The quarter turns, as its holder makes them.

        Returns:
            What is left, and what to undo.

        """
        done = reported_moves(' '.join(moves), 'DF')
        cube = VCube()
        if done:
            cube.rotate(parse_moves(' '.join(done)))

        return follow_scramble(
            scrambled_states('R U2 F'), 'R U2 F', cube.state, done,
        )

    def test_progress(self) -> None:
        """Half a half turn is neither done nor wrong, either way."""
        self.assertEqual(self.follow(), ('R U2 F', ''))
        self.assertEqual(self.follow('R'), ('U2 F', ''))
        self.assertEqual(self.follow('R', 'U'), ('U2 F', ''))
        self.assertEqual(self.follow('R', "U'"), ('U2 F', ''))
        self.assertEqual(self.follow('R', "U'", "U'"), ('F', ''))
        self.assertEqual(self.follow('R', 'U', 'U', 'F'), (None, ''))

    def test_mistake(self) -> None:
        """What to undo is told as the holder sees it."""
        self.assertEqual(self.follow('R', "L'"), ('U2 F', 'L'))
        self.assertEqual(self.follow('R', "L'", 'B'), ('U2 F', "B' L"))


class TestCompare(unittest.TestCase):
    """Rotations found are compared with those asked for."""

    def test_half_turn(self) -> None:
        """A half turn is right either way."""
        self.assertEqual(compare([['x', 'x']], ["x'", "x'"]), (2, 2))
        self.assertEqual(compare([['x', 'x'], ['y']], ['x', 'y']), (2, 3))


class TestSession(unittest.TestCase):
    """The whole session, from its first cue to its last one."""

    @override
    def setUp(self) -> None:
        """Prepare a file."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'session.jsonl'

    def results(self) -> dict[str, list[tuple[bool, str]]]:
        """
        Read the results.

        Returns:
            Those of each cue, in their order.

        """
        results: dict[str, list[tuple[bool, str]]] = {}
        for entry in read_session(self.path):
            if entry['event'] == 'result':
                results.setdefault(entry['id'], []).append(
                    (entry['good'], entry['reason']),
                )

        return results

    def test_without_mistake(self) -> None:
        """Whoever does all that is asked is never told to do it again."""
        recorder = simulate(self.path, {})

        self.assertEqual(recorder.done, set(CUES))
        for name, results in self.results().items():
            with self.subTest(cue=name):
                self.assertEqual(results, [(True, '')])

    def test_mistakes(self) -> None:
        """Each mistake is seen, and only its cue is done again."""
        recorder = simulate(self.path)

        self.assertEqual(recorder.done, set(CUES))
        for name, results in self.results().items():
            wrong = sum(
                fault != 'lost' for fault in FAULTS.get(name, {}).values()
            )
            with self.subTest(cue=name):
                self.assertEqual(
                    [good for good, _ in results], [False] * wrong + [True],
                )

    def test_killed(self) -> None:
        """A session cut anywhere goes on, nothing being asked twice."""
        for seconds in (200, 600, 700):
            simulate(self.path, {}, seconds=seconds)
            with self.path.open('a', encoding='utf-8') as file:
                file.write('{"event": "gy')
        recorder = simulate(self.path, {})

        self.assertLessEqual(
            {cue.id for block in BLOCKS for cue in block.cues},
            recorder.done,
        )
        for name, results in self.results().items():
            with self.subTest(cue=name):
                self.assertEqual(len(results), 1)

    def test_move_missed(self) -> None:
        """A move the cube never told does not stop the solves."""
        with patch.object(Hand, 'face', forgetful(Hand.face)):
            recorder = simulate(self.path, {})

        self.assertEqual(recorder.done, set(CUES))

    def test_nothing_personal(self) -> None:
        """Neither the address nor the serial number is written."""
        simulate(self.path, {}, seconds=60)
        text = self.path.read_text('utf-8')

        self.assertIn('hardware_name', text)
        self.assertNotIn('secret', text)
        self.assertNotIn('serial_number', text)

    def test_judged(self) -> None:
        """The reserved cues are judged apart."""
        simulate(self.path, {})
        entries: list[dict[str, Any]] = read_session(self.path)
        counts = [
            sum(score.cues for score in judge_session(
                entries, DETECTORS['former'], reserved=reserved,
            ).values())
            for reserved in (False, True)
        ]
        judged = [
            cue for block in BLOCKS for cue in block.cues
            if cue.kind in {'turn', 'still'}
        ]

        self.assertEqual(counts, [
            sum(not cue.reserved for cue in judged),
            sum(cue.reserved for cue in judged),
        ])
