"""
Proof that the engine and version 1 record the same solve.

The recorded solve of the benchmarks was replayed in the timer of version
1, from the connection of the cube to the session file, before that timer
was removed (commit c5569ad). ``replays/former_timer.json`` keeps what its
cube said, move by move and with its dates, and the session file it wrote.
The engine is given the same moves, and must write the same file.
"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from typing import Final

from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3

from term_timer.engine.session import SessionOptions
from term_timer.solve import Solve
from term_timer.tests.test_engine_session import MemoryHost
from term_timer.tests.writing import save_solves

CLIENT: Final = 'c1'

DEVICE: Final = 'GAN12uiFp-2EE'

FORMER_PATH: Final = Path(__file__).parent / 'replays' / 'former_timer.json'

SESSION: Final = 'proof'

# Any origin does, a monotonic clock has none
ORIGIN: Final = 10 ** 12


class SameSolveTestCase(unittest.TestCase):
    """The recorded solve, in version 1 and in the engine."""

    def setUp(self) -> None:
        """Load what version 1 did."""
        self.former: dict[str, dict[str, Any]] = json.loads(
            FORMER_PATH.read_text(encoding='utf-8'),
        )

    def compare(
            self, name: str, *, countdown: int = 0, stop_after: int = 0,
    ) -> tuple[str, str]:
        """
        Give the engine a session of version 1.

        Args:
            name: The session.
            countdown: Length of the inspection.
            stop_after: Moves of the solve after which a key stops it,
                0 to let the cube do it.

        Returns:
            The two session files, version 1 first.

        """
        session = self.former[name]
        scramble = json.loads(session['file'])[0]['scramble']

        host = MemoryHost(
            SessionOptions(countdown=countdown, orientation='DF'),
            (scramble, scramble),
        )
        host.play(host.engine.open())
        host.play(host.engine.attach(CLIENT, SOLVED_FACELETS_3x3x3, DEVICE))

        for timed_move in session['moves'].split():
            move, clock = timed_move.split('@')
            host.play(host.engine.move(move, ORIGIN + int(clock)))
            if stop_after and len(
                    host.engine.current.moves,
            ) == stop_after and not host.kept:
                host.play(host.engine.stop(
                    CLIENT, ORIGIN + session['stopped'],
                ))

        # Settled by the gesture of the replay, on both sides
        self.assertEqual(len(host.settled), 1)

        # The dates were set to 0 in the former files
        with TemporaryDirectory() as directory:
            save_solves(
                3, SESSION,
                [Solve(**host.settled[0].result.as_save(0))],
                Path(directory),
            )
            written = Path(directory) / f'3x3x3-{ SESSION }.json'

            return session['file'], written.read_text('utf-8')

    def test_same_solve(self) -> None:
        """Both files are the same, down to the last character."""
        former, engine = self.compare('solved')

        self.assertEqual(former, engine)

        solve = json.loads(engine)[0]
        self.assertEqual(solve['time'], 27_300_000_000)
        self.assertEqual(len(solve['moves'].split()), 70)
        self.assertNotIn('flag', solve)

    def test_same_unfinished_solve(self) -> None:
        """Stopped by a key, both flag the same DNF."""
        former, engine = self.compare('unfinished', stop_after=69)

        self.assertEqual(former, engine)
        self.assertEqual(json.loads(engine)[0]['flag'], 'DNF')

    def test_first_move_after_an_inspection(self) -> None:
        """
        The only wanted difference: version 1 loses the first move.

        Its solve starts when the display wakes up, and no longer solves
        the scramble.
        """
        former, engine = self.compare('inspected', countdown=15)

        before = json.loads(former)[0]['moves'].split()
        after = json.loads(engine)[0]
        moves = after['moves'].split()

        self.assertEqual(len(before), 69)
        self.assertEqual(len(moves), 70)
        self.assertEqual(moves[0], 'L@0')
        self.assertEqual(after['time'], 27_300_000_000)
        self.assertEqual(
            [move.split('@')[0] for move in before],
            [move.split('@')[0] for move in moves[1:]],
        )
