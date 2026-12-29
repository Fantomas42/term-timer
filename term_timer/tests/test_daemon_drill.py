"""Tests for a drill hosted by the daemon."""
import asyncio
import unittest
from collections.abc import Callable
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3

from term_timer.constants import SECOND
from term_timer.daemon.drill import DrillSession
from term_timer.daemon.options import read_request
from term_timer.daemon.settings import Settings
from term_timer.engine.events import RecordedMove
from term_timer.engine.events import Result
from term_timer.hosting.session import Party
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import Kind

SETTINGS = Settings(
    countdown=0, show_steps=True, method='cf4op', orientation='DF',
    origins=frozenset(),
)

TERM = Party('c1', 'term')

SEXY = "R U R' U'"


class TestDrillSession(unittest.TestCase):
    """What the daemon tells of a drill."""

    def setUp(self) -> None:
        """Prepare what is told."""
        self.worker = ThreadPoolExecutor(1)
        self.addCleanup(self.worker.shutdown)
        self.told: list[tuple[str, dict[str, Any]]] = []

    def build(self, **options: Any) -> DrillSession:  # ruff: ignore[any-type]
        """
        Prepare a session.

        Returns:
            The session, not opened yet.

        """
        return DrillSession(
            'a1',
            read_request(
                Fields({'algorithm': SEXY, **options}), SETTINGS, Kind.DRILL,
            ),
            worker=self.worker,
            publish=lambda _, topic, data, __: self.told.append(
                (topic, data),
            ),
        )

    def topics(self) -> list[str]:
        """
        List the topics told since the last time.

        Returns:
            The topics, in order.

        """
        topics = [topic for topic, _ in self.told]
        self.told.clear()

        return topics

    @staticmethod
    def play(scenario: Callable[[], Coroutine[Any, Any, None]]) -> None:
        """Run a scenario, never forever."""
        async def bounded() -> None:
            async with asyncio.timeout(10):
                await scenario()

        asyncio.run(bounded())

    def test_rotation_is_no_move(self) -> None:
        """The speed of a rep leaves the rotations of its algorithm out."""
        session = self.build(algorithm="R U y R' U'")
        kept = session.keep(Result(
            1, 2 * SECOND, '', '', tuple(
                RecordedMove(move, index * SECOND // 2)
                for index, move in enumerate(('R', 'U', 'y', "R'", "U'"))
            ),
        ))

        self.assertEqual(kept.extras[-1].data['tps'], 2.0)

    def test_events(self) -> None:
        """A rep is a result, its averages, then what is measured."""
        async def scenario() -> None:
            session = self.build(orientation='UF')
            await session.open(TERM)
            await session.attach(TERM, {}, SOLVED_FACELETS_3x3x3)
            self.told.clear()
            for index, move in enumerate(SEXY.split()):
                await session.feed(TERM.cid, 'cube.move', Fields(
                    {'move': move, 'clock': index * 100_000_000},
                ))
            said = dict(self.told)
            self.assertEqual(self.topics(), [
                'cube.move', 'session.state',
                'cube.move', 'cube.move', 'cube.move',
                'session.state', 'session.result', 'session.stats',
                'session.drill', 'session.state', 'session.state',
            ])
            self.assertEqual(said['session.result'], {
                'counter': 1, 'time': 300_000_000, 'flag': '', 'saved': False,
            })
            self.assertEqual(said['session.drill'], {
                'algorithm': SEXY, 'htm': 4, 'time': 300_000_000,
                'tps': 4 / 0.3, 'fluency': 100, 'counter': 1,
            })
            await session.close()

        self.play(scenario)

    def test_info(self) -> None:
        """The options come back as they were given."""
        async def scenario() -> None:
            session = self.build(
                algorithm="(R U  R' U')", duration=9, routine=True,
            )
            await session.open(TERM)
            info = session.snapshot['session.info']
            self.assertEqual(info['drill'], {
                'algorithm': SEXY, 'htm': 4, 'qtm': 4,
            })
            self.assertTrue(info['routine'])
            self.assertEqual(info['options'], {
                'solves': 0, 'countdown': 0, 'orientation': 'DF',
                'routine': True, 'algorithm': "(R U  R' U')", 'duration': 9,
            })
            await session.close()

        self.play(scenario)

    def test_duration(self) -> None:
        """The session ends by itself, whatever is under way."""
        async def scenario() -> None:
            for running in (False, True):
                with self.subTest(running=running):
                    session = self.build(duration=0.05)
                    await session.open(TERM)
                    if running:
                        engine = session.engine
                        await session.act(lambda: engine.start('c1', 0))  # ruff: ignore[function-uses-loop-variable]
                    self.told.clear()
                    await asyncio.sleep(0.1)
                    self.assertEqual(self.told, [
                        *[('session.cancel', {
                            'counter': 1, 'reason': 'closed',
                        })] * running,
                        ('session.end', {'reason': 'completed'}),
                    ])

        self.play(scenario)

    def test_duration_of_a_session_over(self) -> None:
        """Nothing waits for the end of a drill already left."""
        async def scenario() -> None:
            session = self.build(duration=60)
            await session.open(TERM)
            timer = session.timer
            await session.close()
            await asyncio.sleep(0)
            self.assertIsNone(session.timer)
            self.assertTrue(timer is not None and timer.cancelled())

        self.play(scenario)

    def test_refusals(self) -> None:
        """What cannot be drilled is refused, and said."""
        for options, message in (
                ({'algorithm': 'R'}, 'too short'),
                ({'algorithm': 'R Q U'}, 'invalid move'),
                ({'algorithm': None}, 'algorithm is a text'),
                ({'duration': -1}, 'duration is a positive number'),
                ({'solves': -1}, 'solves is out of bounds'),
                ({'countdown': 9999}, 'countdown is out of bounds'),
                ({'orientation': 'UD'}, 'Unknown orientation'),
        ):
            with (
                    self.subTest(options),
                    self.assertRaisesRegex(BadRequestError, message),
            ):
                self.build(**options)


if __name__ == '__main__':
    unittest.main()
