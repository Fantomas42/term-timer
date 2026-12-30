"""Tests for the changes of solves asked to a daemon."""
import asyncio
import json
from typing import Any
from unittest.mock import patch

from term_timer.client.connection import DaemonClient
from term_timer.client.consultation import ATTEMPTS
from term_timer.client.consultation import ConsultationError
from term_timer.client.consultation import converted_solves
from term_timer.daemon.calculator import spell_answer
from term_timer.daemon.conversion import page
from term_timer.daemon.queries import read_query
from term_timer.daemon.server import Daemon
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import ProtocolError
from term_timer.solve import SolveData
from term_timer.tests.test_daemon_server import MS
from term_timer.tests.test_daemon_server import SETTINGS
from term_timer.tests.test_daemon_server import ServerTestCase

SECOND = 1000 * MS


def by_hand(date: int) -> SolveData:
    """
    Make a solve up, timed by hand.

    Returns:
        The solve, as it is stored.

    """
    return {'date': date, 'time': 10 * SECOND, 'scramble': 'R U'}


class WritingTestCase(ServerTestCase):
    """A daemon with a session of three solves."""

    def setUp(self) -> None:
        """Write the session."""
        super().setUp()
        self.path = self.solves_directory / '3x3x3.json'
        self.path.write_text(
            json.dumps([by_hand(date) for date in (100, 200, 300)]), 'utf-8',
        )

    @property
    def dates(self) -> list[int]:
        """Dates of the solves written."""
        return [solve['date'] for solve in json.loads(
            self.path.read_text('utf-8'),
        )]


class TestWriting(WritingTestCase):
    """Commands changing the files."""

    def test_two_clients(self) -> None:
        """The second one to delete the same number is told of it."""
        async def scenario(_: Daemon) -> None:
            async with self.client('a') as first, self.client('b') as second:
                self.assertEqual(
                    await first.request('solves.delete', id=2, date=200),
                    {'total': 2},
                )
                self.assertEqual(await self.refusal(
                    second.request('solves.delete', id=2, date=200),
                ), 'conflict')
                self.assertEqual(await self.refusal(
                    second.request('solves.delete', id=3, date=300),
                ), 'not_found')

        self.serve(scenario)
        self.assertEqual(self.dates, [100, 300])

    def test_all_at_once(self) -> None:
        """Nothing is lost of changes asked together."""
        async def scenario(_: Daemon) -> None:
            async with self.client('a') as first, self.client('b') as second:
                await asyncio.gather(*(
                    client.request(
                        'solves.edit', id=rank, date=rank * 100, **change,
                    )
                    for rank in (1, 2, 3)
                    for client, change in (
                        (first, {'flag': 'DNF'}), (second, {'comment': 'x'}),
                    )
                ))

        self.serve(scenario)
        self.assertEqual(json.loads(self.path.read_text('utf-8')), [
            {**by_hand(date), 'flag': 'DNF', 'comment': 'x'}
            for date in (100, 200, 300)
        ])

    def test_refused(self) -> None:
        """What means nothing is refused before anything is read."""
        before = self.path.read_text('utf-8')

        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                for command, args in (
                        ('solves.delete', {'id': 1}),
                        ('solves.delete', {'date': 100}),
                        ('solves.delete', {'id': '1', 'date': 100}),
                        ('solves.edit', {'id': 1, 'date': 100}),
                        ('solves.edit', {'id': 1, 'date': 100, 'flag': 'OK'}),
                        ('solves.edit', {'id': 1, 'date': 100, 'flag': None}),
                        ('solves.delete', {
                            'id': 1, 'date': 100, 'session': '../3x3x3',
                        }),
                        ('solves.delete', {
                            'id': 1, 'date': 100, 'kind': 'train',
                        }),
                ):
                    with self.subTest(command=command, args=args):
                        self.assertEqual(await self.refusal(
                            term.request(command, **args),
                        ), 'bad_request')

        self.serve(scenario)
        self.assertEqual(self.path.read_text('utf-8'), before)

    def test_kinds(self) -> None:
        """The attempts of a day are written where they are."""
        directory = self.solves_directory / 'daily'
        directory.mkdir()
        daily = directory / '3x3x3-2026-12-23.json'
        daily.write_text(json.dumps([by_hand(1)]), 'utf-8')

        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                await term.request(
                    'solves.edit', kind='daily', session='2026-12-23',
                    id=1, date=1, comment='x',
                )

        self.serve(scenario)
        self.assertEqual(
            json.loads(daily.read_text('utf-8')),
            [{**by_hand(1), 'comment': 'x'}],
        )

    def test_add(self) -> None:
        """A battle has its own file, and the daemon judges by itself."""
        solved = {
            'date': 7, 'time': 2 * SECOND, 'scramble': 'R U',
            # Held otherwise in the middle, which changes no face
            'moves': "U'@0 y@50 R'@120", 'device': 'GAN',
        }
        stopped = {**solved, 'moves': "U'@0"}
        stopped.pop('device')

        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                for solve, total in (
                        (solved, 1), (stopped, 2),
                        # Sent again, for want of an answer
                        ({**solved, 'date': 9}, 2),
                ):
                    self.assertEqual(await term.request(
                        'solves.add', kind='match', solve=solve,
                    ), {'total': total})
                await term.request(
                    'solves.edit', kind='match', id=2, date=7, comment='x',
                )

        self.serve(scenario)
        path = self.solves_directory / 'battle' / '3x3x3.json'
        first, second = json.loads(path.read_text('utf-8'))
        self.assertEqual(
            {name: first[name] for name in solved}, solved,
        )
        self.assertEqual(first['timer'], 'Term-Timer')
        self.assertFalse(first.get('flag'))
        self.assertEqual((second['flag'], second['comment']), ('DNF', 'x'))
        self.assertEqual(self.dates, [100, 200, 300])

        _, answer = spell_answer(read_query(
            'solves.list', Fields({'kind': 'match'}), SETTINGS,
        ), self.solves_directory)
        self.assertEqual(json.loads(answer)['total'], 2)

    def test_add_refused(self) -> None:
        """Nothing is made of what is no solve of a battle."""
        solve = {'date': 7, 'time': 1, 'scramble': 'R U', 'moves': "U'@0"}

        wrongs: tuple[dict[str, Any], ...] = (
            {'time': 0}, {'time': '1'}, {'date': 0},
            {'scramble': ''}, {'scramble': 'R $'},
            {'moves': ''}, {'moves': 'R U'}, {'moves': 'R@0\nU@1'},
            {'moves': 'R@-1'}, {'device': 3},
        )
        cases: tuple[tuple[dict[str, Any], str], ...] = (
            ({'kind': 'solve', 'solve': solve}, 'not_allowed'),
            ({'kind': 'daily', 'solve': solve}, 'not_allowed'),
            ({'solve': solve}, 'bad_request'),
            ({'kind': 'match'}, 'bad_request'),
            (
                {'kind': 'match', 'solve': solve, 'session': '../x'},
                'bad_request',
            ),
            *(
                ({'kind': 'match', 'solve': {**solve, **wrong}},
                 'bad_request')
                for wrong in wrongs
            ),
        )

        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                for args, code in cases:
                    with self.subTest(args=args):
                        self.assertEqual(await self.refusal(
                            term.request('solves.add', **args),
                        ), code)

        self.serve(scenario)
        self.assertFalse((self.solves_directory / 'battle').exists())

    def test_disk(self) -> None:
        """A disk that refuses is told about, and the file intact."""
        before = self.path.read_text('utf-8')

        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                with (
                        patch(
                            'term_timer.in_out.os.fsync',
                            side_effect=OSError('No space left on device'),
                        ),
                        self.assertLogs('term_timer.daemon.server', 'ERROR'),
                ):
                    self.assertEqual(await self.refusal(
                        term.request('solves.delete', id=1, date=100),
                    ), 'storage_failed')

        self.serve(scenario)
        self.assertEqual(self.path.read_text('utf-8'), before)


class TestWritingInSession(WritingTestCase):
    """Changes of the session someone is solving in."""

    @staticmethod
    async def solve(client: DaemonClient) -> dict[str, Any]:
        """
        Solve by hand, up to the decision.

        Returns:
            The solve, as it is stored.

        """
        await client.wait_for('session.state', state='scrambling')
        await client.request('attempt.scrambled', clock=0)
        await client.request('attempt.start', clock=0, cause='key')
        await client.request('attempt.stop', clock=9 * SECOND)
        result = await client.wait_for('session.result')
        await client.wait_for('session.state', state='saving')
        solve: dict[str, Any] = result['solve']

        return solve

    def test_solving(self) -> None:
        """A solve under way loses nothing, and the next has its rank."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term, self.client('web') as web:
                await term.request('session.open')
                await term.wait_for('session.state', state='scrambling')
                await term.request('attempt.scrambled', clock=0)
                await term.request('attempt.start', clock=0, cause='key')
                await web.request('solves.delete', id=1, date=100)
                await web.request('solves.edit', id=1, date=200, flag='DNF')
                await term.request('attempt.stop', clock=9 * SECOND)
                await term.request('attempt.settle', verdict='save')
                state = await term.wait_for(
                    'session.state', state='scrambling',
                )
                self.assertEqual(state['counter'], 4)

        self.serve(scenario)
        self.assertEqual(self.dates[:2], [200, 300])
        self.assertEqual(len(self.dates), 3)

    def test_pending_edited(self) -> None:
        """What is written on a pending solve outlives the decision."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term, self.client('web') as web:
                await term.request('session.open')
                solve = await self.solve(term)
                await web.request(
                    'solves.edit', id=4, date=solve['date'], comment='x',
                )
                await term.request('attempt.settle', verdict='plus_two')

        self.serve(scenario)
        last = json.loads(self.path.read_text('utf-8'))[-1]
        self.assertEqual((last['flag'], last['comment']), ('+2', 'x'))

    def test_pending_deleted(self) -> None:
        """A pending solve deleted by someone takes no other with it."""
        for verdict in ('save', 'dnf', 'discard', 'retry'):
            with self.subTest(verdict=verdict):
                async def scenario(
                        _: Daemon, verdict: str = verdict,
                ) -> None:
                    async with self.client() as term:
                        await term.request('session.open')
                        solve = await self.solve(term)
                        await term.request(
                            'solves.delete', id=4, date=solve['date'],
                        )
                        await term.request('attempt.settle', verdict=verdict)

                self.serve(scenario)
                self.assertEqual(self.dates, [100, 200, 300])

    def test_pending_flagged_elsewhere(self) -> None:
        """The solve told is the one of the file, with its averages."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term, self.client('web') as web:
                await term.request('session.open')
                solve = await self.solve(term)
                await web.request(
                    'solves.edit', id=4, date=solve['date'],
                    flag='DNF', comment='x',
                )
                await term.request('attempt.settle', verdict='save')
                told = await term.wait_for('session.solve')
                self.assertEqual(
                    (told['flag'], told['comment'], told['counter']),
                    ('DNF', 'x', 4),
                )
                stats = await term.wait_for('session.stats')
                # The solve of 9 seconds is none any more
                self.assertEqual(stats['best'], 10 * SECOND)

        self.serve(scenario)

    def test_pending_deleted_is_no_solve(self) -> None:
        """A solve the file lost is cancelled, not told as kept."""
        async def scenario(_: Daemon) -> None:
            async with self.client('term', 'session.') as term:
                await term.request('session.open')
                solve = await self.solve(term)
                await term.request('solves.delete', id=4, date=solve['date'])
                await term.request('attempt.settle', verdict='save')

                told: list[tuple[str, dict[str, Any]]] = []
                while not told or told[-1][0] != 'session.scramble':
                    event = await term.events.get()
                    assert event is not None  # ruff: ignore[assert]
                    told.append((event['topic'], event['data']))

                self.assertNotIn('session.solve', dict(told))
                self.assertEqual(
                    dict(told)['session.cancel'],
                    {'counter': 4, 'reason': 'deleted'},
                )
                self.assertEqual(dict(told)['session.stats']['count'], 3)

        self.serve(scenario)

    def test_pending_unreadable(self) -> None:
        """A file broken meanwhile does not hold a solve it has."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                await term.request('session.open')
                await self.solve(term)
                self.path.write_text('{ broken', 'utf-8')
                await term.request('attempt.settle', verdict='save')
                told = await term.wait_for('session.solve')
                self.assertEqual(told['flag'], '')

        with self.assertLogs('term_timer.daemon', 'ERROR'):
            self.serve(scenario)


class TestConversion(WritingTestCase):
    """Files read for a command that shows them, none being written."""

    def ask(self, command: str, **args: Any) -> tuple[str, Any]:  # ruff: ignore[any-type]
        """
        Ask a question, computed here.

        Returns:
            The code and what it comes with.

        """
        code, text = spell_answer(
            read_query(command, Fields(args), SETTINGS),
            self.solves_directory,
        )

        return code, json.loads(text) if code == 'answer' else text

    def test_merge(self) -> None:
        """The last solve of a date stays, and a missing file is told."""
        other = self.home / 'other.json'
        other.write_text(json.dumps([
            by_hand(250), {**by_hand(200), 'comment': 'other'},
        ]), 'utf-8')
        before = self.path.read_text('utf-8')

        code, answer = self.ask('sessions.merge', paths=[
            str(self.path), '/nowhere.json', str(other),
        ])

        self.assertEqual(code, 'answer')
        self.assertEqual(answer['missing'], [1])
        self.assertEqual(answer['total'], 4)
        self.assertEqual(
            [(solve['date'], solve.get('comment'))
             for solve in answer['solves']],
            [(100, None), (200, 'other'), (250, None), (300, None)],
        )
        self.assertEqual(self.path.read_text('utf-8'), before)

    def test_unreadable(self) -> None:
        """A file that is not what it should be is named."""
        for name, content, command, code in (
                ('a.json', '[{', 'sessions.merge', 'storage_failed'),
                ('b.json', '[{"time": 1}]', 'sessions.merge',
                 'storage_failed'),
                ('c.json', '[]', 'solves.import', 'bad_request'),
                ('d.csv', '', 'solves.import', 'bad_request'),
                ('e.csv', 'No.;\n1;2', 'solves.import', 'bad_request'),
        ):
            with self.subTest(name=name):
                path = self.home / name
                path.write_text(content, 'utf-8')
                self.assertEqual(
                    self.ask(command, path=str(path), paths=[str(path)])[0],
                    code,
                )
                self.assertIn(name, self.ask(
                    command, path=str(path), paths=[str(path)],
                )[1])

        self.assertEqual(
            self.ask('solves.import', path='/nowhere.csv')[0], 'not_found',
        )
        self.assertEqual(
            self.ask('solves.import', path=str(self.home))[1]['recognised'],
            False,
        )

    def test_paths(self) -> None:
        """The daemon does not know where its client is."""
        for args in (
                {'command': 'solves.import', 'path': 'export.csv'},
                {'command': 'solves.import', 'path': '/a\0b.csv'},
                {'command': 'solves.import'},
                {'command': 'sessions.merge', 'paths': ['a.json']},
        ):
            command = args.pop('command')
            with (
                    self.subTest(args=args),
                    self.assertRaises(ProtocolError) as caught,
            ):
                read_query(str(command), Fields(args), SETTINGS)
            self.assertEqual(caught.exception.code, 'bad_request')

    def test_pages(self) -> None:
        """A page is never too heavy, nor empty before the end."""
        solves = [by_hand(date) for date in range(10)]
        weight = len(json.dumps(solves[0]))

        for room, sizes in ((weight * 4, [4, 4, 2]), (1, [1] * 10)):
            with (
                    self.subTest(room=room),
                    patch('term_timer.daemon.conversion.PAGE_WEIGHT', room),
            ):
                read: list[SolveData] = []
                pages = []
                while len(read) < 10:
                    answer = page(solves, len(read))
                    read += answer['solves']
                    pages.append(len(answer['solves']))
                self.assertEqual((read, pages), (solves, sizes))

    def test_files_changing(self) -> None:
        """Pages of two contents are never put together."""
        contents = [[by_hand(1), by_hand(2)], [by_hand(2), by_hand(3)]]
        turns = iter([0, 1, 1, 1])

        async def ask(_command: str, *, offset: int) -> dict[str, Any]:
            await asyncio.sleep(0)
            with patch('term_timer.daemon.conversion.PAGE_WEIGHT', 1):
                return page(contents[next(turns)], offset)

        self.assertEqual(
            asyncio.run(converted_solves(ask, 'sessions.merge'))[1],
            contents[1],
        )

        turns = iter([0, 1] * ATTEMPTS)
        with self.assertRaises(ConsultationError):
            asyncio.run(converted_solves(ask, 'sessions.merge'))

    def test_not_a_file(self) -> None:
        """What cannot be opened is told, whatever the reason."""
        folder = self.home / 'folder.csv'
        folder.mkdir()
        code, text = self.ask('solves.import', path=str(folder))

        self.assertEqual(code, 'storage_failed')
        self.assertIn('folder.csv cannot be read', text)
