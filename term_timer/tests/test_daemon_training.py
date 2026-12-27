"""Tests for a training hosted by the daemon: its file, and its cards."""
import asyncio
import json
import tempfile
import unittest
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import patch

from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.transform.invert import invert_moves
from fsrs import Rating

from term_timer.daemon.options import read_request
from term_timer.daemon.queries import QUERIES
from term_timer.daemon.queries import TRAININGS_QUERY
from term_timer.daemon.queries import read_query
from term_timer.daemon.settings import Settings
from term_timer.daemon.training import TrainingSession
from term_timer.hosting.session import Party
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import Kind
from term_timer.protocol.frames import ProtocolError
from term_timer.tests.trainings import CARDLESS
from term_timer.tests.trainings import REVIEW
from term_timer.tests.trainings import make_trainings

MS = 1_000_000

SETTINGS = Settings(
    countdown=0, show_steps=True, method='cf4op',
    orientation='DF', origins=frozenset(),
)

TERM = Party('c1', 'term')

PLL_CASE = 'Aa'


class TrainingTestCase(unittest.TestCase):
    """A training file, and sessions writing in it."""

    def setUp(self) -> None:
        """Prepare the file, and what is told."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / 'CFOP' / 'OLL.json'
        self.path.parent.mkdir()
        self.path.write_text(json.dumps(make_trainings().as_save()), 'utf-8')
        self.before = self.content
        self.worker = ThreadPoolExecutor(1)
        self.addCleanup(self.worker.shutdown)
        self.told: list[tuple[str, dict[str, Any]]] = []

    @property
    def content(self) -> dict[str, Any]:
        """What the file holds."""
        content: dict[str, Any] = json.loads(self.path.read_text('utf-8'))

        return content

    def build(self, code: str = REVIEW, **options: Any) -> TrainingSession:  # ruff: ignore[any-type]
        """
        Prepare a session on a case.

        Returns:
            The session, not opened yet.

        """
        return TrainingSession(
            'a1',
            read_request(
                Fields({
                    'step': 'oll', 'cases': [code], 'fsrs': True,
                    'rating': 'auto', **options,
                }), SETTINGS, Kind.TRAIN,
            ),
            worker=self.worker,
            publish=lambda _, topic, data, __: self.told.append(
                (topic, data),
            ),
            directory=self.directory,
        )

    def data(self, topic: str) -> dict[str, Any]:
        """
        Find the last event of a topic.

        Returns:
            Its data.

        """
        return next(
            data for name, data in reversed(self.told) if name == topic
        )

    @staticmethod
    def play(scenario: Coroutine[Any, Any, None]) -> None:
        """Run a scenario, never forever."""
        async def bounded() -> None:
            async with asyncio.timeout(10):
                await scenario

        asyncio.run(bounded())

    @staticmethod
    async def attempt(session: TrainingSession, time: int = 1500) -> None:
        """Make an attempt by hand, up to its decision."""
        engine = session.engine
        await session.act(lambda: engine.scrambled(0))
        await session.act(lambda: engine.start('c1', 0))
        await session.act(lambda: engine.stop('c1', time * MS))

    @staticmethod
    async def settle(
            session: TrainingSession, verdict: str = 'save', rating: int = 0,
    ) -> None:
        """Decide of an attempt."""
        await session.act(
            lambda: session.engine.settle(verdict, rating=rating),
        )


class TestTrainingSession(TrainingTestCase):
    """What an attempt leaves behind, whatever happens to it."""

    def test_written_at_its_stop(self) -> None:
        """The time is safe before the decision, the card follows it."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            await self.attempt(session)
            case = self.content[REVIEW]
            self.assertEqual(case['timings'], [2000, 1500])
            self.assertEqual(case['fsrs'], self.before[REVIEW]['fsrs'])
            self.assertTrue(self.data('session.result')['saved'])

            await self.settle(session, rating=3)
            card = self.content[REVIEW]['fsrs']
            self.assertNotEqual(card, self.before[REVIEW]['fsrs'])
            told = self.data('session.train')
            self.assertEqual(told['rating'], 'Good')
            self.assertEqual(told['card']['due'], card['due'])

        self.play(scenario())

    def test_taken_back(self) -> None:
        """Nothing is left of it, a case never trained being gone."""
        async def scenario() -> None:
            for code in (REVIEW, CARDLESS, '20'):
                for verdict in ('discard', 'retry'):
                    session = self.build(code)
                    await session.open(TERM)
                    await self.attempt(session)
                    self.assertNotEqual(self.content, self.before)
                    await self.settle(session, verdict)
                    self.assertEqual(self.content, self.before)

        self.play(scenario())

    def test_two_sessions(self) -> None:
        """Both attempts are kept, the last card on top of the first."""
        async def scenario() -> None:
            first, second = self.build(), self.build()
            for session in (first, second):
                await session.open(TERM)
            await self.attempt(first, 1100)
            await self.attempt(second, 1200)
            await self.settle(first, rating=3)
            card = self.content[REVIEW]['fsrs']
            await self.settle(second, rating=3)

            case = self.content[REVIEW]
            self.assertEqual(case['timings'], [2000, 1100, 1200])
            self.assertNotEqual(case['fsrs'], card)
            for code in self.before:
                if code != REVIEW:
                    self.assertEqual(self.content[code], self.before[code])

        self.play(scenario())

    def test_taken_back_under_another(self) -> None:
        """Only the time discarded goes, not the one written after it."""
        async def scenario() -> None:
            first, second = self.build(), self.build()
            for session in (first, second):
                await session.open(TERM)
            await self.attempt(first, 1100)
            await self.attempt(second, 1200)
            await self.settle(second, rating=3)
            card = self.content[REVIEW]['fsrs']
            await self.settle(first, 'discard')

            case = self.content[REVIEW]
            self.assertEqual(case['timings'], [2000, 1200])
            self.assertEqual(case['fsrs'], card)

        self.play(scenario())

    def test_file_changed_meanwhile(self) -> None:
        """A solution chosen by hand during the session is not lost."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            await self.attempt(session)
            content = self.content
            content[CARDLESS]['solution'] = "R U R'"
            self.path.write_text(json.dumps(content), 'utf-8')
            await self.settle(session, rating=2)
            self.assertEqual(self.content[CARDLESS]['solution'], "R U R'")
            self.assertEqual(self.content[REVIEW]['timings'], [2000, 1500])

        self.play(scenario())

    def test_unreadable(self) -> None:
        """A broken file is never written over, the decision tries again."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            intact = self.path.read_text('utf-8')
            self.path.write_text('{ broken', 'utf-8')
            with self.assertLogs('term_timer.daemon', 'ERROR'):
                await self.attempt(session)
            self.assertEqual(self.path.read_text('utf-8'), '{ broken')
            self.assertFalse(self.data('session.result')['saved'])

            with self.assertRaises(ProtocolError):
                await self.settle(session, rating=3)
            self.assertEqual(self.path.read_text('utf-8'), '{ broken')

            self.path.write_text(intact, 'utf-8')
            await self.settle(session, rating=3)
            self.assertEqual(self.content[REVIEW]['timings'], [2000, 1500])
            self.assertNotEqual(
                self.content[REVIEW]['fsrs'], self.before[REVIEW]['fsrs'],
            )

        self.play(scenario())

    def test_disk_full(self) -> None:
        """An attempt not written at its stop is by its decision."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            with (
                    patch(
                        'term_timer.daemon.storage.write_atomically',
                        side_effect=OSError('No space left'),
                    ),
                    self.assertLogs('term_timer.daemon', 'ERROR'),
            ):
                await self.attempt(session)
            self.assertEqual(self.content, self.before)
            await self.settle(session)
            self.assertEqual(self.content[REVIEW]['timings'], [2000, 1500])

        self.play(scenario())

    def test_closed_before_the_decision(self) -> None:
        """The attempt stays as it was written."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            await self.attempt(session)
            await session.close()
            self.assertEqual(self.content[REVIEW]['timings'], [2000, 1500])

        self.play(scenario())

    def test_new_cases(self) -> None:
        """A case counts once it has a card, not when it is given up."""
        async def scenario() -> None:
            session = self.build('20', cases=[], filter=['Dot'], state=['new'])
            await session.open(TERM)
            for verdict, rating, count in (
                    ('discard', 0, 0), ('save', 0, 0), ('save', 3, 1),
            ):
                await self.attempt(session)
                await self.settle(session, verdict, rating)
                self.assertEqual(session.introduced, count)

        self.play(scenario())

    def test_no_duration(self) -> None:
        """An attempt whose moves share one date is written, and rated."""
        async def scenario() -> None:
            session = self.build(PLL_CASE, step='pll')
            path = self.path.with_name('PLL.json')
            await session.open(TERM)
            await session.attach(TERM, {'name': 'GAN'}, SOLVED_FACELETS_3x3x3)
            engine = session.engine
            scramble = engine.current.scramble
            for index, move in enumerate(scramble):
                clock = index * MS
                await session.act(partial(engine.move, str(move), clock))
            for move in scramble.transform(invert_moves):
                await session.act(partial(engine.move, str(move), clock))

            self.assertEqual(self.data('session.state')['state'], 'saving')
            self.assertEqual(self.data('session.result')['time'], 0)
            rating = self.data('session.result')['rating']
            case = json.loads(path.read_text('utf-8'))[PLL_CASE]
            self.assertEqual(case['timings'], [0])
            self.assertEqual(case['fsrs']['due'], rating['card']['due'])

            await self.settle(session)
            told = self.data('session.train')
            self.assertEqual((told['time'], told['rating']), (
                0, rating['name'],
            ))

        self.play(scenario())

    def test_free_play(self) -> None:
        """Nothing is written nor rated, and nothing is asked."""
        async def scenario() -> None:
            session = self.build(free_play=True)
            await session.open(TERM)
            await self.attempt(session)
            told = self.data('session.train')
            self.assertTrue(told['free_play'])
            self.assertEqual(told['rating'], '')
            self.assertEqual(self.data('session.scramble')['index'], 2)
            self.assertEqual(self.content, self.before)
            with self.assertRaises(ProtocolError):
                await self.settle(session)

        self.play(scenario())


class TestTrainingRequests(TrainingTestCase):
    """What is asked about trainings."""

    def test_refused(self) -> None:
        """What means nothing is refused before anything is opened."""
        for options in (
                {'step': 'magic'}, {'rating': 'mood'}, {'cases': '27'},
                {'cases': ['27'], 'filter': ['Dot']}, {'oldest': 'two'},
                {'orientation': 'UD'}, {'fsrs': 'yes'},
        ):
            with self.subTest(options), self.assertRaises(BadRequestError):
                read_request(
                    Fields({'step': 'oll', **options}), SETTINGS, Kind.TRAIN,
                )

    def test_list(self) -> None:
        """The cases come with what was trained of them, as stored."""
        query = read_query(
            TRAININGS_QUERY, Fields({'step': 'oll', 'filter': ['Dot']}),
            SETTINGS,
        )
        found = QUERIES[TRAININGS_QUERY](
            self.directory, {**query.args, 'directory': self.directory},
        )
        self.assertEqual(found['total'], 57)
        self.assertEqual(found['matching'], len(found['cases']))
        self.assertEqual(
            found['trainings'],
            {
                code: self.before[code] for code in found['cases']
                if code in self.before
            },
        )
        self.assertEqual(json.loads(json.dumps(found)), found)

    def test_ratings(self) -> None:
        """The numbers are the ones of FSRS, from the worst."""
        self.assertEqual(
            [Rating(number).name for number in range(1, 5)],
            ['Again', 'Hard', 'Good', 'Easy'],
        )


if __name__ == '__main__':
    unittest.main()
