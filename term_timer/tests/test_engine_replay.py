"""
Proof that the engine and version 1 record the same solve.

The recorded solve of the benchmarks is replayed in the timer of version
1, from the connection of the cube to the session file. What its cube
said, move by move and with its dates, is then given to the engine, and
the two session files are compared as text.
"""
import asyncio
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from random import Random
from typing import Final
from typing import cast
from unittest.mock import patch

from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3

from term_timer.bluetooth.annotations import MoveEventDict
from term_timer.bluetooth.annotations import RotationEventDict
from term_timer.bluetooth.replay import ReplayFileDict
from term_timer.engine.session import SessionOptions
from term_timer.in_out import save_solves
from term_timer.interface.bluetooth import Bluetooth
from term_timer.solve import Solve
from term_timer.tests.test_engine_session import MemoryHost
from term_timer.timer import Timer

CLIENT: Final = 'c1'

REPLAY_PATH: Final = (
    Path(__file__).parents[2] / 'benchmarks' / 'replay.json'
)

# The 27 seconds of the recording are waited for, but faster. The dates
# of the moves are the ones of the file, whatever the pace.
SPEED: Final = 100

SESSION: Final = 'proof'

TIMEOUT: Final = 20.0

CubeEvent = MoveEventDict | RotationEventDict


class FormerSession:
    """A session of version 1, replayed to its session file."""

    def __init__(
            self,
            replay: ReplayFileDict,
            directory: Path,
            *,
            countdown: int = 0,
            stop_after: int = 0,
    ) -> None:
        """
        Prepare the session.

        Args:
            replay: The solve to replay.
            directory: Where the session file is written.
            countdown: Length of the inspection.
            stop_after: Moves after which a key stops the solve, 0 to
                let the cube do it.

        """
        self.events: list[CubeEvent] = []
        self.stop_after = stop_after

        self.timer = Timer(
            cube_size=3, iterations=0,
            easy_cross=False, x_cross=False, edges_oriented=False,
            scramble=replay['solves'][0]['scramble'], scrambles=[],
            session=SESSION, free_play=False,
            show_highlights=False, show_doctor=False, show_cube=False,
            show_reconstruction=False, show_tps_graph=False,
            show_time_graph=False, show_fluency_graph=False,
            show_recognition_graph=False, show_steps=True,
            method='cf4op', orientation='DF',
            countdown=countdown, metronome=0,
            stack=[], rng=Random(1),  # noqa: S311
        )
        self.timer.save_directory = directory
        self.timer.bluetooth_replay = replay

    async def getch(self, mode: str, *_: object) -> str:
        """
        Stand for the keyboard, which only ever stops the solve.

        Returns:
            The key stopping the solve, when there is one to press.

        """
        if mode == 'stop' and self.stop_after:
            while len(self.timer.moves) < self.stop_after:  # noqa: ASYNC110
                await asyncio.sleep(0)
            return ' '

        await asyncio.Event().wait()
        return ''

    async def play(self) -> None:
        """Run the session, from the cube connected to the solve saved."""
        sleep = asyncio.sleep
        handle = Bluetooth.handle_bluetooth_move

        async def hurried(delay: float, result: None = None) -> None:
            await sleep(delay / SPEED, result)

        def recorded(bluetooth: Bluetooth, event: CubeEvent) -> None:
            self.events.append(event)
            handle(bluetooth, event)

        with (
                patch('asyncio.sleep', hurried),
                patch.object(Bluetooth, 'handle_bluetooth_move', recorded),
                patch.object(self.timer, 'getch', self.getch),
                patch('term_timer.interface.sounds.SoundPlayer.post'),
                redirect_stdout(io.StringIO()),
        ):
            async with asyncio.timeout(TIMEOUT):
                await self.timer.bluetooth_connect()
                await self.timer.start()
                await self.timer.bluetooth_disconnect()


class SameSolveTestCase(unittest.TestCase):
    """The recorded solve, in version 1 and in the engine."""

    def setUp(self) -> None:
        """Load the replay, and prepare a directory for each version."""
        self.replay = cast(
            'ReplayFileDict',
            json.loads(REPLAY_PATH.read_text(encoding='utf-8')),
        )

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.former = Path(directory.name) / 'v1'
        self.engine = Path(directory.name) / 'v2'
        self.former.mkdir()
        self.engine.mkdir()

    def compare(
            self, *, countdown: int = 0, stop_after: int = 0,
    ) -> tuple[str, str]:
        """
        Record the solve twice.

        Returns:
            The two session files, version 1 first.

        """
        session = FormerSession(
            self.replay, self.former,
            countdown=countdown, stop_after=stop_after,
        )
        asyncio.run(session.play())
        former = self.read(self.former)

        host = MemoryHost(
            SessionOptions(countdown=countdown, orientation='DF'),
            (self.replay['solves'][0]['scramble'],) * 2,
        )
        host.play(host.engine.open())
        host.play(host.engine.attach(
            CLIENT, SOLVED_FACELETS_3x3x3, self.replay['device']['name'],
        ))
        for event in session.events:
            host.play(host.engine.move(
                event['move'], event['clock'],
            ))
            if stop_after and len(
                    host.engine.current.moves,
            ) == stop_after and not host.kept:
                host.play(host.engine.stop(CLIENT, session.timer.end_time))

        # Settled by the gesture of the replay, on both sides
        self.assertEqual(len(host.settled), 1)

        # Only the wall clock differs, and the engine has none
        date = json.loads(former)[0]['date']
        save_solves(
            3, SESSION,
            [Solve(**host.settled[0].result.as_save(date))],
            self.engine,
        )

        return former, self.read(self.engine)

    @staticmethod
    def read(directory: Path) -> str:
        """
        Read a session file.

        Returns:
            Its whole content.

        """
        return (directory / f'3x3x3-{ SESSION }.json').read_text('utf-8')

    def test_same_solve(self) -> None:
        """Both files are the same, down to the last character."""
        former, engine = self.compare()

        self.assertEqual(former, engine)

        solve = json.loads(engine)[0]
        self.assertEqual(solve['time'], 27_300_000_000)
        self.assertEqual(len(solve['moves'].split()), 70)
        self.assertNotIn('flag', solve)

    def test_same_unfinished_solve(self) -> None:
        """Stopped by a key, both flag the same DNF."""
        replay = deepcopy(self.replay)
        solve = replay['solves'][0]
        solve['solution'] = ' '.join(solve['solution'].split()[:-1])
        self.replay = replay

        former, engine = self.compare(stop_after=69)

        self.assertEqual(former, engine)
        self.assertEqual(json.loads(engine)[0]['flag'], 'DNF')

    def test_first_move_after_an_inspection(self) -> None:
        """
        The only wanted difference: version 1 loses the first move.

        Its solve starts when the display wakes up, and no longer solves
        the scramble.
        """
        former, engine = self.compare(countdown=15)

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
