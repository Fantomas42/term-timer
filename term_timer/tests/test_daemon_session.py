"""Tests for a session hosted by the daemon, without any network."""
import asyncio
import json
import tempfile
import unittest
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from unittest.mock import patch

from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3

from term_timer.daemon.options import ScrambleDrawer
from term_timer.daemon.options import read_request
from term_timer.daemon.settings import Settings
from term_timer.daemon.solving import SolvingSession
from term_timer.engine.events import End
from term_timer.hosting.session import Party
from term_timer.in_out import load_solves
from term_timer.protocol.frames import LINK_TOPIC
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import ProtocolError

MS = 1_000_000

SETTINGS = Settings(
    countdown=0, show_steps=True, method='cf4op',
    orientation='DF', origins=frozenset(),
)

TERM = Party('c1', 'term')
CAST = Party('c2', 'cast')

SCRAMBLE = "R U R' U'"
SOLUTION = ('U', 'R', "U'", "R'")


class TestOptions(unittest.TestCase):
    """What a client asks for is completed and checked."""

    def test_defaults(self) -> None:
        """The configuration stands for what is left out."""
        request = read_request(Fields({}), SETTINGS)

        self.assertEqual(request.name, '')
        self.assertEqual(request.rules.method, 'cf4op')
        self.assertEqual(request.rules.orientation, 'DF')
        self.assertTrue(request.rules.retry)
        self.assertEqual(request.as_options, {
            'solves': 0, 'countdown': 0, 'method': 'cf4op',
            'orientation': 'DF', 'show_steps': True,
        })

    def test_names(self) -> None:
        """Special scrambles have a session of their own."""
        named = read_request(
            Fields({'session': 'soir', 'seed': 'a'}), SETTINGS,
        )
        self.assertEqual(named.name, 'soir-seed-a')
        self.assertEqual(named.as_options['session'], 'soir')

        for options, name in (
                ({'session': 'default'}, ''),
                ({'session': 'soir'}, 'soir'),
                ({'seed': 5}, 'seed-5'),
                ({'session': 'a', 'seed': 'b', 'easy_cross': True},
                 'a-seed-b-easy-cross'),
                ({'x_cross': True}, 'x-cross'),
                ({'edges_oriented': True}, 'edges-oriented'),
                ({'iterations': 12}, 'iterations-12'),
                ({'scramble': 'R', 'seed': 'b'}, ''),
                ({'scrambles': ['R'], 'iterations': 12}, ''),
        ):
            with self.subTest(options=options):
                self.assertEqual(
                    read_request(Fields(options), SETTINGS).name, name,
                )

    def test_refused(self) -> None:
        """What means nothing is refused before anything is opened."""
        for options in (
                {'session': '../solves'}, {'session': '.hidden'},
                {'session': 'a\\b'}, {'session': 'a\0'},
                {'session': 'a' * 101}, {'session': 3},
                {'seed': '../../x'}, {'seed': 1.5},
                {'cube_size': 1}, {'cube_size': 8}, {'cube_size': '3'},
                {'solves': -1}, {'countdown': 1e9}, {'countdown': -1},
                {'method': 'magic'}, {'orientation': 'UD'},
                {'iterations': 10 ** 9}, {'free_play': 1},
                {'scramble': 'Q'}, {'scrambles': ['R', '4Rw']},
                {'scrambles': 'R U'},
        ):
            with (
                    self.subTest(options=options),
                    self.assertRaises(BadRequestError),
            ):
                read_request(Fields(options), SETTINGS)

    def test_draw(self) -> None:
        """Scrambles are drawn, imposed, or gone through."""
        def draw(options: dict[str, Any], count: int = 2) -> list[str]:
            drawer = ScrambleDrawer(read_request(Fields(options), SETTINGS))
            return [str(drawer.draw()) for _ in range(count)]

        self.assertEqual(draw({'scramble': 'R U'}), ['R U', 'R U'])
        self.assertEqual(
            draw({'scrambles': ['R', 'U']}, 3), ['R', 'U', 'None'],
        )
        first, second = draw({'seed': 'a'})
        self.assertNotEqual(first, second)
        self.assertEqual(draw({'seed': 'a'}), [first, second])
        for name in ('easy_cross', 'x_cross', 'edges_oriented'):
            self.assertNotEqual(draw({name: True}, 1), ['None'])


class TestSolvingSession(unittest.TestCase):  # ruff: ignore[too-many-public-methods]
    """The engine, the file and the clients together."""

    def setUp(self) -> None:
        """Prepare a directory, a worker, and what is told."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.worker = ThreadPoolExecutor(1)
        self.addCleanup(self.worker.shutdown)
        self.told: list[tuple[str, dict[str, Any], str]] = []
        self.clock = 0

    def build(self, **options: Any) -> SolvingSession:  # ruff: ignore[any-type]
        """
        Prepare a session.

        Returns:
            The session, not opened yet.

        """
        return SolvingSession(
            'a1',
            read_request(
                Fields({'scramble': SCRAMBLE, **options}), SETTINGS,
            ),
            worker=self.worker,
            publish=lambda _, topic, data, origin: self.told.append(
                (topic, data, origin),
            ),
            directory=self.directory,
            pilot_delay=0.02,
        )

    @staticmethod
    def run_in_loop(scenario: Coroutine[Any, Any, None]) -> None:
        """Run a scenario, never forever."""
        async def bounded() -> None:
            async with asyncio.timeout(10):
                await scenario

        asyncio.run(bounded())

    def topics(self) -> list[str]:
        """
        Read what was told, and forget it.

        Returns:
            The topics, the states by their name.

        """
        topics = [
            data['state'] if topic == 'session.state' else topic
            for topic, data, _ in self.told
        ]
        self.told.clear()

        return topics

    def data(self, topic: str) -> dict[str, Any]:
        """
        Find the last event of a topic.

        Returns:
            Its data.

        """
        return next(
            data for name, data, _ in reversed(self.told) if name == topic
        )

    def solves(self, session: str = '') -> list[tuple[int, str]]:
        """
        Read the file the way version 1 does.

        Returns:
            The time and the flag of each solve.

        """
        return [
            (solve.time, solve.flag)
            for solve in load_solves(3, session, self.directory)
        ]

    async def turn(self, session: SolvingSession, *moves: str) -> None:
        """Turn the cube of the source."""
        for move in moves:
            self.clock += 100 * MS
            await session.feed(TERM.cid, 'cube.move', Fields({
                'move': move, 'clock': self.clock, 'serial': None,
            }))

    async def solve(self, session: SolvingSession) -> None:
        """Open a session, and solve a cube up to the decision."""
        await session.open(TERM)
        await session.attach(
            TERM, {'name': 'GAN'}, SOLVED_FACELETS_3x3x3,
        )
        await self.turn(session, *SCRAMBLE.split(), *SOLUTION)

    def test_order_of_a_solve(self) -> None:
        """The attempt is written at its stop, then settled."""
        async def scenario() -> None:
            session = self.build(show_steps=False)
            await session.open(TERM)
            self.assertEqual(self.topics(), [
                'session.info', 'session.stats',
                'configure', 'init', 'session.scramble', 'scrambling',
            ])

            await session.attach(
                TERM, {'name': 'GAN'}, SOLVED_FACELETS_3x3x3,
            )
            await self.turn(session, *SCRAMBLE.split(), *SOLUTION[:-1])
            self.topics()
            self.assertEqual(self.solves(), [])

            await self.turn(session, SOLUTION[-1])
            result = self.data('session.result')
            self.assertEqual(self.topics(), [
                'cube.move', 'stop', 'session.result', 'session.stats',
                'saving',
            ])
            self.assertEqual(result, {
                'counter': 1, 'time': 300 * MS, 'flag': '', 'saved': True,
                'solve': json.loads(
                    (self.directory / '3x3x3.json').read_text('utf-8'),
                )[0],
            })
            self.assertEqual(self.solves(), [(300 * MS, '')])

            await session.act(lambda: session.engine.settle('save'))
            solve = self.data('session.solve')
            self.assertEqual(self.topics(), [
                'session.solve', 'init', 'session.scramble', 'scrambling',
            ])
            self.assertEqual(solve['moves'], "U@0 R@100 U'@200 R'@300")
            self.assertEqual(solve['session'], 'default')
            self.assertTrue(solve['steps'])
            self.assertEqual(self.solves(), [(300 * MS, '')])

        self.run_in_loop(scenario())

    def test_taken_back(self) -> None:
        """A discard removes what was written, and says so."""
        async def scenario() -> None:
            session = self.build()
            await self.solve(session)
            self.assertEqual(len(self.solves()), 1)
            self.topics()

            await session.act(lambda: session.engine.settle('discard'))
            self.assertEqual(self.data('session.stats')['count'], 0)
            self.assertEqual(
                self.topics()[:2], ['session.cancel', 'session.stats'],
            )
            self.assertEqual(self.solves(), [])

        self.run_in_loop(scenario())

    def test_flag(self) -> None:
        """A decision corrects what was written."""
        async def scenario() -> None:
            session = self.build()
            engine = session.engine
            await session.open(TERM)
            for verdict in ('plus_two', 'dnf'):
                await session.act(lambda: engine.scrambled(0))
                await session.act(lambda: engine.start('c1', 0))
                await session.act(lambda: engine.stop('c1', 5))
                self.assertEqual(self.solves()[-1], (5, ''))
                await session.act(
                    lambda verdict=verdict: engine.settle(verdict),  # type: ignore[misc]
                )

            self.assertEqual(self.data('session.solve')['flag'], 'DNF')
            self.assertEqual(self.data('session.stats')['count'], 2)
            self.assertEqual(self.solves(), [(5, '+2'), (5, 'DNF')])

        self.run_in_loop(scenario())

    def test_counter_and_records(self) -> None:
        """A session goes on where its file stopped."""
        async def scenario() -> None:
            for _ in range(2):
                session = self.build()
                await self.solve(session)
                await session.close()

            self.assertEqual(self.data('session.result')['counter'], 2)

            session = self.build()
            self.told.clear()
            await session.open(TERM)
            await session.act(lambda: session.engine.scrambled(0))
            await session.act(lambda: session.engine.start('c1', 0))
            await session.act(lambda: session.engine.stop('c1', 5))
            self.assertEqual(self.data('session.record'), {
                'kind': 'single', 'scope': 'session', 'value': 5,
                'previous': 300 * MS, 'delta': 5 - 300 * MS, 'counter': 3,
            })

        with patch('term_timer.config.STATS_SESSION_SERIES', []):
            self.run_in_loop(scenario())

    def test_free_play(self) -> None:
        """Nothing is written, and the averages only know the session."""
        async def scenario() -> None:
            await self.solve(self.build(free_play=True))

            self.assertFalse(self.data('session.result')['saved'])
            self.assertEqual(self.data('session.stats')['count'], 1)
            self.assertTrue(self.data('session.solve')['free_play'])
            self.assertEqual(self.topics()[-1], 'scrambling')
            self.assertEqual(list(self.directory.iterdir()), [])

        self.run_in_loop(scenario())

    def test_full_disk(self) -> None:
        """A solve refused by the disk waits for a disk taking it."""
        write = 'term_timer.daemon.storage.write_atomically'

        async def scenario() -> None:
            session = self.build()
            with (
                    patch(write, side_effect=OSError('No space left')),
                    self.assertLogs('term_timer.daemon', 'ERROR') as log,
            ):
                await self.solve(session)
                self.assertFalse(self.data('session.result')['saved'])
                self.assertEqual(self.data('session.stats')['count'], 1)

                with self.assertRaises(ProtocolError) as caught:
                    await session.act(
                        lambda: session.engine.settle('save'),
                    )

            self.assertEqual(caught.exception.code, 'storage_failed')
            self.assertEqual(session.engine.state, 'saving')
            # The log has all it takes to write it by hand
            self.assertIn("R'@300", ''.join(log.output))

            await session.act(lambda: session.engine.settle('save'))
            self.assertEqual(self.solves(), [(300 * MS, '')])

        self.run_in_loop(scenario())

    def test_full_disk_until_the_end(self) -> None:
        """A session that must end does, and says what it lost."""
        async def scenario() -> None:
            session = self.build()
            with (
                    patch(
                        'term_timer.daemon.storage.write_atomically',
                        side_effect=OSError('No space left'),
                    ),
                    self.assertLogs('term_timer', 'ERROR') as log,
            ):
                await self.solve(session)
                await session.shut(End.STOPPED)

            self.assertEqual(
                self.data('session.end'), {'reason': 'stopped'},
            )
            self.assertIn('without its last solve', ''.join(log.output))

        self.run_in_loop(scenario())

    def test_discard_of_an_unsaved_solve(self) -> None:
        """Taking back what was never written needs no disk."""
        async def scenario() -> None:
            session = self.build()
            with (
                    patch(
                        'term_timer.daemon.storage.write_atomically',
                        side_effect=OSError('No space left'),
                    ),
                    self.assertLogs('term_timer.daemon', 'ERROR'),
            ):
                await self.solve(session)
                await session.act(
                    lambda: session.engine.settle('discard'),
                )

            self.assertEqual(self.data('session.stats')['count'], 0)
            self.assertEqual(session.engine.state, 'scrambling')

        self.run_in_loop(scenario())

    def test_discard_after_two_full_disks(self) -> None:
        """What was never written takes no other solve away."""
        path = self.directory / '3x3x3.json'
        path.write_text(json.dumps([
            {'date': date, 'time': date * 10 ** 9, 'scramble': 'R'}
            for date in (1, 2, 3)
        ]), 'utf-8')

        async def scenario() -> None:
            session = self.build()
            with (
                    patch(
                        'term_timer.daemon.storage.write_atomically',
                        side_effect=OSError('No space left'),
                    ),
                    self.assertLogs('term_timer.daemon', 'ERROR'),
            ):
                await self.solve(session)
                with self.assertRaises(ProtocolError):
                    await session.act(
                        lambda: session.engine.settle('save'),
                    )
                await session.act(
                    lambda: session.engine.settle('discard'),
                )

            stats = self.data('session.stats')
            self.assertEqual((stats['count'], stats['mean']), (3, 2 * 10 ** 9))

        self.run_in_loop(scenario())

    def test_unreadable_file(self) -> None:
        """A session whose file is damaged is not opened."""
        (self.directory / '3x3x3.json').write_text('[{', 'utf-8')

        async def scenario() -> None:
            with self.assertRaises(ProtocolError) as caught:
                await self.build().open(TERM)
            self.assertEqual(caught.exception.code, 'storage_failed')

        self.run_in_loop(scenario())

    def test_bug(self) -> None:
        """A bug halfway ends the session instead of freezing it."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            with (
                    patch.object(
                        session.drawer, 'draw', side_effect=KeyError('bug'),
                    ),
                    self.assertLogs('term_timer.hosting.session', 'ERROR'),
                    self.assertRaises(ProtocolError) as caught,
            ):
                await session.act(session.engine.skip)

            self.assertEqual(caught.exception.code, 'internal')
            self.assertEqual(
                self.data('session.end'), {'reason': 'crashed'},
            )
            with self.assertRaises(ProtocolError) as caught:
                await session.close()
            self.assertEqual(caught.exception.code, 'unknown_session')

        self.run_in_loop(scenario())

    def test_source_lost(self) -> None:
        """What was known of the cube is forgotten with it."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            await session.attach(
                CAST, {'name': 'GAN'}, SOLVED_FACELETS_3x3x3,
            )
            await session.feed(
                CAST.cid, 'cube.battery', Fields({'level': 80}),
            )
            self.assertEqual(self.told[-1][2], CAST.cid)
            snapshot = session.summary['snapshot']
            self.assertEqual(snapshot['cube.battery'], {'level': 80})
            self.assertEqual(snapshot['cube.facelets'], {
                'facelets': SOLVED_FACELETS_3x3x3,
            })
            self.assertEqual(
                snapshot['session.info']['source'],
                {'cid': 'c2', 'name': 'cast', 'device': 'GAN'},
            )
            self.topics()

            await session.leave(CAST.cid)
            self.assertEqual(
                self.topics(), ['cube.link', 'session.info', 'init'],
            )
            snapshot = session.summary['snapshot']
            self.assertEqual(
                snapshot['cube.link'],
                {'connected': False, 'reason': 'lost'},
            )
            self.assertNotIn('cube.battery', snapshot)
            self.assertNotIn('cube.facelets', snapshot)
            self.assertIsNone(snapshot['session.info']['source'])

        self.run_in_loop(scenario())

    def test_link_said_lost(self) -> None:
        """A source whose cube is gone says so, and stays connected."""
        async def scenario() -> None:
            session = self.build()
            await self.solve(session)
            await session.act(lambda: session.engine.settle('save'))
            self.told.clear()
            await session.feed(TERM.cid, 'cube.link', Fields(
                {'connected': False, 'reason': 'lost', 'clock': 5},
            ))

            topic, data, origin = self.told[0]
            self.assertEqual((topic, origin), ('cube.link', TERM.cid))
            self.assertEqual(data['clock'], 5)
            self.assertEqual(session.engine.state, 'init')
            with self.assertRaises(ProtocolError) as caught:
                await self.turn(session, 'R')
            self.assertEqual(caught.exception.code, 'not_source')

            # Looking for it again comes before having it
            await session.feed(TERM.cid, 'cube.link', Fields(
                {'connected': False, 'reason': 'scanning'},
            ))
            await session.attach(
                TERM, {'name': 'GAN'}, SOLVED_FACELETS_3x3x3,
            )
            self.assertNotIn('cube.link', session.summary['snapshot'])

        self.run_in_loop(scenario())

    def test_detach(self) -> None:
        """A session goes on by hand."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            await session.attach(TERM, {}, SOLVED_FACELETS_3x3x3)
            await session.detach()

            self.assertIsNone(session.source)
            self.assertIn('attempt.scrambled', session.engine.accepts)
            with self.assertRaises(ProtocolError):
                await session.detach()

        self.run_in_loop(scenario())

    def test_moves_that_mean_nothing(self) -> None:
        """A move refused is told to nobody."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            await session.attach(TERM, {}, SOLVED_FACELETS_3x3x3)
            self.told.clear()

            for topic, data in (
                    ('cube.move', {'move': 'Q', 'clock': 1}),
                    ('cube.move', {'move': 'R'}),
                    ('cube.move', {'move': 'R', 'clock': 'now'}),
                    ('cube.move', {'move': 'R', 'clock': 1, 'serial': 'a'}),
                    ('cube.move', {'move': 'x', 'clock': 1}),
                    ('cube.rotation', {'move': 'R', 'clock': 1}),
                    ('cube.hold', {'up': 'U', 'front': 'D', 'clock': 1}),
                    ('cube.hold', {'up': 'U', 'clock': 1}),
                    ('cube.hold', {'up': 'U', 'front': 'F'}),
            ):
                with (
                        self.subTest(topic=topic, data=data),
                        self.assertRaises(BadRequestError),
                ):
                    await session.feed(TERM.cid, topic, Fields(data))

            self.assertEqual(self.told, [])

        self.run_in_loop(scenario())

    def test_hold(self) -> None:
        """The last hold is told to who comes later, until the cube goes."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            await session.attach(TERM, {}, SOLVED_FACELETS_3x3x3)
            hold = {'up': 'U', 'front': 'R', 'sure': True, 'clock': 1}
            await session.feed(TERM.cid, 'cube.hold', Fields(hold))

            self.assertEqual(session.engine.held, 'UR')
            self.assertEqual(session.summary['snapshot']['cube.hold'], hold)

            await session.lose_source('lost')
            self.assertNotIn('cube.hold', session.summary['snapshot'])
            self.assertEqual(session.engine.held, 'DF')

        self.run_in_loop(scenario())

    def test_pilot_back_in_time(self) -> None:
        """A client crashed in front of the prompt finds it again."""
        async def scenario() -> None:
            session = self.build()
            await self.solve(session)
            await session.leave(TERM.cid)
            self.assertIsNone(
                session.summary['snapshot']['session.info']['pilot'],
            )

            await session.take(CAST)
            with self.assertRaises(ProtocolError) as caught:
                await session.take(TERM)
            self.assertEqual(caught.exception.code, 'pilot_taken')

            await asyncio.sleep(0.05)
            snapshot = session.summary['snapshot']
            self.assertEqual(snapshot['session.state']['state'], 'saving')
            self.assertEqual(snapshot['session.result']['time'], 300 * MS)
            await session.act(lambda: session.engine.settle('save'))

        self.run_in_loop(scenario())

    def test_pilot_never_back(self) -> None:
        """The attempt is kept, and the session ends."""
        async def scenario() -> None:
            session = self.build()
            await self.solve(session)
            await session.leave(TERM.cid)
            await asyncio.sleep(0.2)

            self.assertEqual(
                self.data('session.end'), {'reason': 'abandoned'},
            )
            self.assertEqual(self.data('session.solve')['counter'], 1)
            self.assertEqual(self.solves(), [(300 * MS, '')])
            await session.leave(TERM.cid)

        self.run_in_loop(scenario())

    def test_suspicious_solve(self) -> None:
        """At home a doubtful solve is kept, and the doubt logged."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            await session.attach(TERM, {}, SOLVED_FACELETS_3x3x3)
            await self.turn(session, *SCRAMBLE.split())
            with self.assertLogs(
                    'term_timer.hosting.session', 'WARNING',
            ) as log:
                for index, move in enumerate(SOLUTION):
                    await session.feed(TERM.cid, 'cube.move', Fields({
                        'move': move, 'clock': self.clock + index,
                        'serial': index * 2,
                    }))

            self.assertIn('serial_gap', log.output[0])
            self.assertEqual(len(self.solves()), 1)

        self.run_in_loop(scenario())

    def test_two_sessions_one_file(self) -> None:
        """Two sessions of the same name do not erase each other."""
        async def scenario() -> None:
            sessions = [self.build(), self.build()]
            for session in sessions:
                await self.solve(session)
            for session in sessions:
                await session.close()

            self.assertEqual(len(self.solves()), 2)

        self.run_in_loop(scenario())

    def test_end_of_a_list(self) -> None:
        """A list of scrambles ends its session."""
        async def scenario() -> None:
            session = self.build(scrambles=['R', 'U'], scramble='')
            await session.open(TERM)
            self.assertEqual(self.data('session.scramble')['total'], 2)
            await session.act(session.engine.skip)
            await session.act(session.engine.skip)

            self.assertEqual(
                self.data('session.end'), {'reason': 'completed'},
            )
            json.dumps([data for _, data, _ in self.told])

        self.run_in_loop(scenario())

    def test_file_broken_meanwhile(self) -> None:
        """A file that cannot be read any more keeps the count."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            session.store.path.write_text('[{', 'utf-8')
            session.shifted = True
            with self.assertLogs('term_timer.daemon.solving', 'ERROR'):
                self.assertEqual(session.recount(), session.engine.counter)
            self.assertFalse(session.shifted)

        self.run_in_loop(scenario())

    def test_nothing_to_decide_of(self) -> None:
        """A decision about nothing is a bug, which is told."""
        with self.assertRaisesRegex(RuntimeError, 'Nothing to decide'):
            self.build().settle(Mock())

    def test_already_over(self) -> None:
        """A session that ended is neither ended again nor cried over."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            await session.close()
            self.topics()
            await session.shut(End.ABANDONED)
            await session.leave(TERM.cid)
            self.assertEqual(self.told, [])

        self.run_in_loop(scenario())

    def test_source_lost_too_late(self) -> None:
        """A source leaving a session which ends meanwhile stops nothing."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            await session.attach(TERM, {}, SOLVED_FACELETS_3x3x3)
            with (
                    patch.object(
                        session, 'lose_source',
                        side_effect=ProtocolError('unknown_session', 'Over'),
                    ),
                    self.assertLogs('term_timer.hosting', 'INFO') as log,
            ):
                await session.leave(TERM.cid)
            self.assertIn('Over', ' '.join(log.output))
            self.assertIsNone(session.pilot)
            await session.close()

        self.run_in_loop(scenario())

    def test_bug_between_two_inputs(self) -> None:
        """A bug that leaves nothing halfway does not end the session."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            with (
                    self.assertLogs('term_timer.hosting', 'ERROR'),
                    self.assertRaises(ProtocolError) as caught,
            ):
                await session.act(Mock(side_effect=KeyError))
            self.assertEqual(caught.exception.code, 'internal')
            self.assertFalse(session.engine.ended)

        self.run_in_loop(scenario())

    def test_link_told_before(self) -> None:
        """The link told just before the cube is attached is kept."""
        async def scenario() -> None:
            session = self.build()
            await session.open(TERM)
            link = {'connected': True}
            session.snapshot[LINK_TOPIC] = link
            await session.attach(TERM, {}, SOLVED_FACELETS_3x3x3)
            self.assertIs(session.snapshot[LINK_TOPIC], link)

        self.run_in_loop(scenario())

    def test_ghost_without_splits(self) -> None:
        """A race whose ghost cannot be analysed is still a race."""
        session = self.build(show_steps=True)
        ghost = Mock(date=1, ghost_splits=Mock(side_effect=KeyError))
        with (
                patch(
                    'term_timer.daemon.solving.elect_ghost',
                    return_value=ghost,
                ),
                self.assertLogs('term_timer.daemon.solving', 'ERROR') as log,
        ):
            self.assertTrue(session.elect())
        self.assertIs(session.ghost, ghost)
        self.assertEqual(session.splits, ())
        self.assertIn('cannot be analysed', log.output[0])
