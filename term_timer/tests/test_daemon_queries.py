"""Tests for the questions computed out of the way of the solves."""
import asyncio
import json
import os
import signal
import time
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any
from unittest.mock import patch

from fsrs import Card

from term_timer.annotations import ListingFilters
from term_timer.client.connection import DaemonGoneError
from term_timer.daemon import calculator
from term_timer.daemon.calculator import spell_answer
from term_timer.daemon.queries import get_doctor
from term_timer.daemon.queries import list_ghosts
from term_timer.daemon.queries import read_cards
from term_timer.daemon.queries import read_query
from term_timer.daemon.server import Daemon
from term_timer.daemon.storage import kind_directory
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import ProtocolError
from term_timer.tests import test_solve_short
from term_timer.tests.test_daemon_server import MS
from term_timer.tests.test_daemon_server import SETTINGS
from term_timer.tests.test_daemon_server import ServerTestCase
from term_timer.tests.test_daemon_server import cubed

SECOND = 1000 * MS


def alive(pid: int) -> bool:
    """
    Tell whether a process is there, on a system without ``/proc`` too.

    Returns:
        True until it is over, and its parent knows it.

    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False

    return True


class QueriesTestCase(ServerTestCase):
    """A daemon with sessions, one of them never read to its end."""

    def setUp(self) -> None:
        """Write the sessions."""
        super().setUp()
        self.write('3x3x3', 5)
        self.write('3x3x3-soir', 2)

    def write(self, name: str, count: int) -> None:
        """Write a session of solves, a second longer each time."""
        (self.solves_directory / f'{ name }.json').write_text(json.dumps([
            {
                'date': rank + len(name) * 100,
                'time': rank * SECOND,
                'scramble': 'R U',
            }
            for rank in range(1, count + 1)
        ]), 'utf-8')

    def block(self) -> dict[str, list[str]]:
        """
        Make a session whose reading never ends.

        Returns:
            The arguments asking for it.

        """
        os.mkfifo(self.solves_directory / '3x3x3-stuck.json')

        return {'sessions': ['stuck']}

    @staticmethod
    async def computing(daemon: Daemon, count: int = 1) -> list[int]:
        """
        Wait for computations to be under way.

        Returns:
            Their processes.

        """
        while True:
            pids = [
                calculation.process.pid
                for calculation in daemon.calculator.calculations
                if calculation.process is not None
                and calculation.process.pid is not None
            ]
            if len(pids) >= count:
                return pids
            await asyncio.sleep(0.001)

    @staticmethod
    async def gone(pid: int) -> None:
        """Wait for a process to be over."""
        while alive(pid):  # ruff: ignore[async-busy-wait]
            await asyncio.sleep(0.001)


class TestAnswers(QueriesTestCase):
    """What the answers say."""

    def test_selection(self) -> None:
        """The solves asked for are the ones counted."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                for args, total in (
                        ({}, 7),
                        ({'sessions': ['default']}, 5),
                        ({'sessions': ['soir', 'default']}, 7),
                        ({'excluded': ['default']}, 2),
                        ({'sessions': ['nope']}, 0),
                        ({'devices': ['GAN']}, 0),
                        ({'cube_size': 2}, 0),
                ):
                    for command in (
                            'stats.get', 'graph.get', 'solves.find',
                            'cfop.get',
                    ):
                        with self.subTest(command, args=args):
                            answer = await term.request(command, **args)
                            self.assertEqual(answer['total'], total)

        self.serve(scenario)

    def test_figures(self) -> None:
        """Times are nanoseconds, the averages the ones asked for."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                stats = await term.request(
                    'stats.get', sessions=['default'], series=['mo3'],
                )
                self.assertEqual(stats['best'], SECOND)
                self.assertEqual(
                    [(serie['kind'], serie['size'])
                     for serie in stats['series']],
                    [('mo', 3)],
                )

                graph = await term.request(
                    'graph.get', sessions=['default'], series=[],
                )
                self.assertEqual(
                    graph['times'], [rank * SECOND for rank in range(1, 6)],
                )
                self.assertEqual(graph['series'], [])

                found = await term.request(
                    'solves.find', sort='time', limit=1,
                    filters={'min_time': 3 * SECOND},
                )
                self.assertEqual(
                    (found['total'], found['matched']), (7, 3),
                )

        self.serve(scenario)

    def test_solve(self) -> None:
        """A solve comes with its analysis, when it has its moves."""
        short = test_solve_short.TestSolveShort()
        short.setUp()
        (self.solves_directory / '3x3x3-cube.json').write_text(
            json.dumps([short.solve.as_save]), 'utf-8',
        )

        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                answer = await term.request(
                    'solves.get', sessions=['cube'], id=1,
                )
                self.assertEqual(answer['solve'], short.solve.as_save)
                self.assertEqual(
                    (answer['session'], answer['id']), ('cube', 1),
                )
                self.assertEqual(answer['analysis']['method'], 'cf4op')

                answer = await term.request('solves.get', id=2)
                self.assertIsNone(answer['analysis'])

                answer = await term.request('solves.get', id=99)
                self.assertEqual(answer, {'total': 8, 'solve': None})

                answer = await term.request('doctor.get', trend=True)
                self.assertEqual(answer['analysable'], 1)
                self.assertEqual(answer['report']['total'], 1)
                self.assertIsNone(answer['previous'])

        self.serve(scenario)

    def test_kinds(self) -> None:
        """A solve and a diagnosis come from where their kind is kept."""
        short = test_solve_short.TestSolveShort()
        short.setUp()
        for rank, kind in enumerate(('daily', 'ghost', 'match'), 1):
            directory = kind_directory(self.solves_directory, kind)
            directory.mkdir()
            (directory / '3x3x3-same.json').write_text(json.dumps([
                {**short.solve.as_save, 'date': rank * 1000 + number}
                for number in range(rank)
            ]), 'utf-8')

        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                for rank, kind in enumerate(('daily', 'ghost', 'match'), 1):
                    for sessions in (['same'], []):
                        with self.subTest(kind, sessions=sessions):
                            args = {'kind': kind, 'sessions': sessions}
                            answer = await term.request(
                                'solves.get', id=1, **args,
                            )
                            self.assertEqual(answer['total'], rank)
                            self.assertEqual(
                                answer['solve']['date'], rank * 1000,
                            )
                            self.assertEqual(
                                answer['analysis']['method'], 'cf4op',
                            )
                            answer = await term.request('doctor.get', **args)
                            self.assertEqual(answer['analysable'], rank)

                # The ones of ``solve``, said or not
                unsaid: dict[str, str] = {}
                for said in (unsaid, {'kind': 'solve'}):
                    with self.subTest(said=said):
                        answer = await term.request(
                            'solves.get', id=1, **said,
                        )
                        self.assertEqual(
                            (answer['total'], answer['session']),
                            (7, 'default'),
                        )
                        answer = await term.request('doctor.get', **said)
                        self.assertEqual(answer['analysable'], 0)

        self.serve(scenario)

    def test_kind_without_directory(self) -> None:
        """A kind never played has no solve, and it is no error."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                for sessions in ([], ['2026-12-29'], ['one', 'two']):
                    with self.subTest(sessions=sessions):
                        args = {'kind': 'daily', 'sessions': sessions}
                        self.assertEqual(
                            await term.request('solves.get', id=0, **args),
                            {'total': 0, 'solve': None},
                        )
                        answer = await term.request('doctor.get', **args)
                        self.assertEqual(answer['analysable'], 0)
                        self.assertIsNone(answer['report'])

        self.serve(scenario)

    def test_sessions(self) -> None:
        """Every session tells what it holds, whatever the cube."""
        self.write('2x2x2-petit', 3)

        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                answer = await term.request('sessions.list')
                self.assertEqual(
                    [(session['cube_size'], session['name'],
                      session['total'], session['best'])
                     for session in answer['sessions']],
                    [(2, 'petit', 3, SECOND), (3, 'default', 5, SECOND),
                     (3, 'soir', 2, SECOND)],
                )
                answer = await term.request('sessions.list', cube_size=2)
                self.assertEqual(len(answer['sessions']), 1)

        self.serve(scenario)

    def test_file_changed(self) -> None:
        """An answer is about the files as they are, never as they were."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                for count in (5, 6, 3):
                    self.write('3x3x3', count)
                    answer = await term.request(
                        'stats.get', sessions=['default'],
                    )
                    self.assertEqual(answer['total'], count)

        self.serve(scenario)

    def test_file_broken(self) -> None:
        """A file nobody can read is named, and only stops its readers."""
        broken = self.solves_directory / '3x3x3-broken.json'

        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                for content in ('{', '[1]', '[{"date": 1}]', '\xff'):
                    broken.write_text(content, 'latin-1')
                    with self.subTest(content), self.assertRaises(
                            ProtocolError,
                    ) as refusal:
                        await term.request('stats.get')
                    self.assertEqual(
                        refusal.exception.code, 'storage_failed',
                    )
                    self.assertIn(broken.name, str(refusal.exception))

                await term.request('stats.get', sessions=['soir'])

        self.serve(scenario)


class TestReading(ServerTestCase):
    """What is refused before anything is computed."""

    def test_refusals(self) -> None:
        """An argument that means nothing is a bad request."""
        for command, args in (
                ('stats.get', {'cube_size': 9}),
                ('stats.get', {'sessions': 'soir'}),
                ('stats.get', {'sessions': ['../secret']}),
                ('stats.get', {'trim': 'p5x'}),
                ('stats.get', {'series': ['mb3']}),
                ('stats.get', {'series': ['ao5', 'ao5']}),
                ('stats.get', {'distribution': -1}),
                ('solves.find', {'sort': 'name'}),
                ('solves.find', {'filters': []}),
                ('solves.find', {'filters': {'min_time': '3'}}),
                ('solves.get', {}),
                ('solves.get', {'id': 1, 'method': 'magic'}),
                ('solves.get', {'id': 1, 'kind': 'train'}),
                ('doctor.get', {'orientation': 'UD'}),
                ('doctor.get', {'kind': '../daily'}),
                ('doctor.get', {'window': 'all'}),
        ):
            with (
                    self.subTest(command, args=args),
                    self.assertRaises(BadRequestError),
            ):
                read_query(command, Fields(args), SETTINGS)

    def test_defaults(self) -> None:
        """What is not said is what the daemon is set to."""
        query = read_query('doctor.get', Fields({'method': ''}), SETTINGS)

        self.assertEqual(query.args['method'], SETTINGS.method)
        self.assertEqual(query.args['orientation'], SETTINGS.orientation)
        self.assertEqual(query.constants, {})

        query = read_query('solves.find', Fields({}), SETTINGS)
        self.assertEqual(query.args['filters'], ListingFilters())

    def test_too_large(self) -> None:
        """An answer no frame can hold is refused, not sent."""
        query = read_query('sessions.list', Fields({}), SETTINGS)

        with patch.object(calculator, 'MAX_FRAME', calculator.ENVELOPE):
            code, message = spell_answer(query, self.solves_directory)

        self.assertEqual(code, 'too_large')
        self.assertIn('bytes', message)


class TestComputations(QueriesTestCase):
    """What becomes of the computations, and of everything else."""

    def test_out_of_the_way(self) -> None:
        """A long question holds neither the others nor a solve."""
        stuck = self.block()

        async def scenario(daemon: Daemon) -> None:
            async with self.client('term', 'session.') as term:
                asked = asyncio.create_task(
                    term.request('stats.get', **stuck),
                )
                await self.computing(daemon)

                await cubed(term)
                await term.wait_for('session.state', state='scrambled')
                await term.request('stats.get')
                self.assertFalse(asked.done())

                # Someone writes, at last
                (self.solves_directory / '3x3x3-stuck.json').write_text(
                    '[]', 'utf-8',
                )
                self.assertEqual((await asked)['total'], 0)

        self.serve(scenario)

    def test_client_gone(self) -> None:
        """Nobody computes for a client that left."""
        stuck = self.block()

        async def scenario(daemon: Daemon) -> None:
            hurried = self.client('hurried')
            await hurried.open()
            waiting = [
                asyncio.create_task(hurried.request('stats.get', **stuck))
                for _ in range(calculator.SIMULTANEOUS + 2)
            ]
            pids = await self.computing(daemon, calculator.SIMULTANEOUS)
            await hurried.close()
            for request in waiting:
                with self.assertRaises(DaemonGoneError):
                    await request
            for pid in pids:
                await self.gone(pid)

            async with self.client() as term:
                await term.request('stats.get')
            self.assertEqual(daemon.calculator.calculations, set())

        self.serve(scenario)

    def test_computation_killed(self) -> None:
        """A computation that dies is an error, not a silence."""
        stuck = self.block()

        async def scenario(daemon: Daemon) -> None:
            async with self.client() as term:
                asked = asyncio.create_task(
                    term.request('stats.get', **stuck),
                )
                os.kill((await self.computing(daemon))[0], signal.SIGKILL)
                self.assertEqual(await self.refusal(asked), 'internal')
                await term.request('stats.get')

        with self.assertLogs('term_timer.daemon', 'ERROR'):
            self.serve(scenario)

    def test_computation_never_started(self) -> None:
        """No process left for a question is an error, not a silence."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                with patch.object(
                        calculator.Calculation, 'run',
                        side_effect=OSError(24, 'Too many open files'),
                ):
                    asked = asyncio.create_task(term.request('stats.get'))
                    async with asyncio.timeout(5):
                        self.assertEqual(
                            await self.refusal(asked), 'internal',
                        )
                await term.request('stats.get')

        with self.assertLogs('term_timer.daemon', 'ERROR'):
            self.serve(scenario)

    def test_daemon_stopped(self) -> None:
        """A daemon asked to stop does not wait for its computations."""
        stuck = self.block()
        pids: list[int] = []
        asked: list[asyncio.Task[Any]] = []
        started = time.monotonic()

        async def scenario(daemon: Daemon) -> None:
            term = self.client()
            await term.open()
            asked.extend(
                asyncio.create_task(term.request('stats.get', **stuck))
                for _ in range(calculator.SIMULTANEOUS + 1)
            )
            pids.extend(
                await self.computing(daemon, calculator.SIMULTANEOUS),
            )
            daemon.ask_to_stop()
            for request in asked:
                with self.assertRaises((DaemonGoneError, ProtocolError)):
                    await request

        self.serve(scenario)
        self.assertLess(time.monotonic() - started, 5)
        for pid in pids:
            self.assertFalse(alive(pid))

    def test_order(self) -> None:
        """Each answer goes with its question, whichever comes first."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as one, self.client() as other:
                answers = await asyncio.gather(*(
                    term.request(
                        'stats.get', sessions=[name],
                    )
                    for name in ('default', 'soir') * 5
                    for term in (one, other)
                ))
                self.assertEqual(
                    [answer['total'] for answer in answers],
                    [5, 5, 2, 2] * 5,
                )

        self.serve(scenario)

    def test_doctor_trend(self) -> None:
        """The window before the last one is told when there is one."""
        short = test_solve_short.TestSolveShort()
        short.setUp()
        (self.solves_directory / '3x3x3.json').write_text(json.dumps([
            {
                **short.solve.as_save,
                'date': 5000 + number, 'time': short.solve.time + number,
            }
            for number in range(3)
        ]), 'utf-8')
        for window, former in ((2, 1), (3, None)):
            with self.subTest(window=window):
                query = read_query('doctor.get', Fields({
                    'trend': True, 'window': window,
                }), SETTINGS)
                answer = get_doctor(self.solves_directory, query.args)
                self.assertEqual(answer['analysable'], 3)
                self.assertEqual(answer['report']['total'], window)
                self.assertEqual(
                    answer['previous'] and answer['previous']['total'], former,
                )

    def test_doctor_sessions(self) -> None:
        """The sessions of each window are counted apart."""
        short = test_solve_short.TestSolveShort()
        short.setUp()
        for name, numbers in (
                ('3x3x3', range(4)), ('3x3x3-soir', range(4, 6)),
        ):
            (self.solves_directory / f'{ name }.json').write_text(json.dumps([
                {
                    **short.solve.as_save,
                    'date': 5000 + number, 'time': short.solve.time + number,
                }
                for number in numbers
            ]), 'utf-8')

        query = read_query('doctor.get', Fields({
            'trend': True, 'window': 3,
        }), SETTINGS)
        answer = get_doctor(self.solves_directory, query.args)

        self.assertEqual(
            list(answer['sessions'].items()), [('soir', 2), ('default', 1)],
        )
        self.assertEqual(answer['previous_sessions'], {'default': 3})

    def test_doctor_cards(self) -> None:
        """The cards of what the doctor sends to the trainer are told."""
        now = datetime.now(UTC)

        def trained(**dues: timedelta | None) -> str:
            return json.dumps({
                code: {
                    'last_date': 1, 'timings': [1000],
                    **({} if due is None else {
                        'fsrs': Card(due=now + due).to_dict(),
                    }),
                }
                for code, due in dues.items()
            })

        directory = self.solves_directory / 'trainings'
        (directory / 'CFOP').mkdir(parents=True)
        (directory / 'CFOP' / 'PLL.json').write_text(trained(
            Ua=timedelta(days=-3), Gb=timedelta(days=2),
            T=timedelta(hours=-1), F=None,
        ), 'utf-8')
        (directory / 'CFOP' / 'CROSS.json').write_text(
            trained(cross=None), 'utf-8',
        )
        (directory / 'CFOP' / 'F2L.json').write_text('{broken', 'utf-8')

        command = 'term-timer train -s '
        commands = [
            command + rest for rest in (
                'pll', 'pll -c "Ua"', 'pll -c "Gb"', 'pll -c "F"',
                # No card, a broken file and no file at all
                'cross', 'f2l', 'oll -c "27"',
            )
        ]
        with self.assertLogs('term_timer.daemon.queries', 'WARNING'):
            told = read_cards(['', *commands], directory)

        self.assertEqual(list(told), commands[:4])
        for (case, days), item in zip(
                (('', None), ('Ua', -3), ('Gb', 2), ('F', None)),
                told.values(), strict=True,
        ):
            with self.subTest(case):
                self.assertEqual((item['step'], item['case']), ('PLL', case))
                self.assertEqual(item['overdue'], 2)
                self.assertEqual(
                    item['due'],
                    None if days is None
                    else (now + timedelta(days=days)).timestamp(),
                )

    def test_nothing_yet(self) -> None:
        """A kind never written to has no solve."""
        query = read_query('doctor.get', Fields({'kind': 'ghost'}), SETTINGS)
        self.assertEqual(
            get_doctor(self.solves_directory, query.args),
            {
                'analysable': 0, 'report': None, 'previous': None,
                'sessions': {}, 'previous_sessions': {},
                'trainings': {},
            },
        )

    def test_broken_files(self) -> None:
        """A file that cannot be read is named."""
        daily = kind_directory(self.solves_directory, 'daily')
        daily.mkdir()
        for path, command in (
                (self.solves_directory / '3x3x3.json', 'doctor.get'),
                (daily / '3x3x3-2026-08-09.json', 'dailies.list'),
        ):
            path.write_text('[{', 'utf-8')
            with self.subTest(command):
                code, message = spell_answer(
                    read_query(command, Fields({}), SETTINGS),
                    self.solves_directory,
                )
                self.assertEqual(code, 'storage_failed')
                self.assertIn('cannot be read', message)

    def test_ghost_never_raced(self) -> None:
        """A scramble whose attempts were all deleted is not listed."""
        directory = kind_directory(self.solves_directory, 'ghost')
        directory.mkdir()
        (directory / '3x3x3-R_U.json').write_text('[]', 'utf-8')
        query = read_query('ghosts.list', Fields({}), SETTINGS)
        self.assertNotIn(
            'R_U', str(list_ghosts(self.solves_directory, query.args)),
        )
