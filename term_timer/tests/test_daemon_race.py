"""Tests for the races hosted by the daemon: daily, ghost, routine."""
import asyncio
import json
from datetime import date
from typing import Any
from unittest.mock import patch

from cubing_algs.parsing import parse_moves
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.transform.invert import invert_moves

from term_timer.client.connection import DaemonClient
from term_timer.daemon import options as options_mod
from term_timer.daemon.options import daily_scramble
from term_timer.daemon.options import read_request
from term_timer.daemon.server import Daemon
from term_timer.in_out import scramble_to_key
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import Kind
from term_timer.protocol.frames import ProtocolError
from term_timer.tests.test_daemon_server import MS
from term_timer.tests.test_daemon_server import SETTINGS
from term_timer.tests.test_daemon_server import ServerTestCase
from term_timer.tests.test_daemon_server import turn
from term_timer.tests.test_ghost import make_solve
from term_timer.tests.writing import save_solves

DAY = '2026-08-09'

UNRACEABLE = 'has no reconstruction to race (DNF or not analysable).'


class FakeDate(date):
    """A clock that goes past midnight."""

    now = DAY

    @classmethod
    def today(cls) -> 'FakeDate':
        """
        Give the day.

        Returns:
            The one that was set.

        """
        return cls.fromisoformat(cls.now)


class RaceTestCase(ServerTestCase):
    """A daemon whose solves are read back from its files."""

    def stored(self, kind: str, name: str) -> list[dict[str, Any]]:
        """
        Read a file of races.

        Returns:
            Its solves, none without a file.

        """
        path = self.solves_directory / kind / f'3x3x3-{ name }.json'
        if not path.exists():
            return []
        solves: list[dict[str, Any]] = json.loads(path.read_text('utf-8'))

        return solves

    @staticmethod
    async def manual(
            term: DaemonClient, verdict: str = 'save', time: int = 2000 * MS,
    ) -> dict[str, Any]:
        """
        Time an attempt on the keyboard.

        Returns:
            What was written down, empty when nothing was.

        """
        await term.request('attempt.scrambled', clock=0)
        await term.request('attempt.start', clock=0, cause='key')
        await term.request('attempt.stop', clock=time)
        await term.request('attempt.settle', verdict=verdict)
        if verdict == 'discard':
            return {}

        return await term.wait_for('session.solve')


class TestOptions(RaceTestCase):
    """What names a race."""

    def test_target(self) -> None:
        """A race says what it races, and imposes its scramble."""
        daily = read_request(Fields({'date': DAY}), SETTINGS, Kind.DAILY)
        self.assertEqual(daily.target, {'date': DAY})
        self.assertEqual(daily.as_options['date'], DAY)
        self.assertNotIn('routine', daily.as_options)
        self.assertFalse(daily.rules.retry)

        ghost = read_request(
            Fields({'reference': 3, 'sessions': ['a'], 'routine': True}),
            SETTINGS, Kind.GHOST,
        )
        self.assertEqual(ghost.target, {'reference': 3, 'sessions': ['a']})
        self.assertIs(ghost.as_options['routine'], True)  # ruff: ignore[boolean-positional-value-in-call]

    def test_refused(self) -> None:
        """What names nothing is refused."""
        for kind, options in (
                (Kind.DAILY, {'date': '../../x'}),
                (Kind.DAILY, {'date': '2026-02-30'}),
                (Kind.DAILY, {'date': '20260809'}),
                (Kind.DAILY, {'date': 5}),
                (Kind.GHOST, {}),
                (Kind.GHOST, {'reference': 1.5}),
                (Kind.GHOST, {'reference': 'abcd', 'sessions': 'a'}),
        ):
            with (
                    self.subTest(options=options),
                    self.assertRaises(BadRequestError),
            ):
                read_request(Fields(options), SETTINGS, kind)

    def test_day_of_now(self) -> None:
        """A daemon running for days knows the day it is."""
        with patch.object(options_mod, 'date', FakeDate):
            for day in ('2026-12-31', '2027-01-01'):
                FakeDate.now = day
                request = read_request(Fields({}), SETTINGS, Kind.DAILY)
                self.assertEqual(request.target, {'date': day})


class TestDaily(RaceTestCase):
    """The scramble of a day, written in the file of that day."""

    def test_attempts(self) -> None:
        """Every attempt is kept in its file, and told as a daily."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term, self.client(
                    'cast', 'session.',
            ) as other:
                await term.request(
                    'session.open', kind='daily', options={'date': DAY},
                )
                info = await term.wait_for('session.info')
                self.assertEqual(info['kind'], 'daily')
                self.assertEqual(info['name'], DAY)
                self.assertEqual(info['race'], {
                    'scramble': daily_scramble(3, DAY),
                    'label': '', 'time': None,
                })
                first = await term.wait_for('session.scramble')
                solve = await self.manual(term, 'dnf')
                self.assertEqual(solve['session'], DAY)
                self.assertEqual(solve['flag'], 'DNF')
                self.assertNotIn('routine', solve)
                solve = await self.manual(term)
                self.assertEqual(solve['flag'], '')
                await self.manual(term, 'discard')
                second = await term.wait_for('session.scramble')
                self.assertEqual(first['scramble'], second['scramble'])

                while (event := await other.events.get()):
                    self.assertEqual(event['src'], 'daily')
                    if event['topic'] == 'session.solve':
                        break

        self.serve(scenario)
        self.assertEqual(
            [solve.get('flag', '') for solve in self.stored('daily', DAY)],
            ['DNF', ''],
        )
        self.assertEqual(list(self.solves_directory.glob('*.json')), [])

    def test_midnight(self) -> None:
        """The day is the one of the scramble, however late it ends."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term, self.client() as late:
                FakeDate.now = '2026-12-31'
                await term.request('session.open', kind='daily')
                FakeDate.now = '2027-01-01'
                solve = await self.manual(term)
                self.assertEqual(solve['session'], '2026-12-31')

                await late.request('session.open', kind='daily')
                info = await late.wait_for('session.info')
                self.assertEqual(info['name'], '2027-01-01')

        with patch.object(options_mod, 'date', FakeDate):
            self.serve(scenario)
        self.assertEqual(len(self.stored('daily', '2026-12-31')), 1)

    def test_two_terminals(self) -> None:
        """Two sessions of a day write in one file, losing nothing."""
        async def scenario(_: Daemon) -> None:
            async with self.client('a') as one, self.client('b') as two:
                for term in (one, two):
                    await term.request(
                        'session.open', kind='daily', options={'date': DAY},
                    )
                await asyncio.gather(*(
                    self.manual(term, time=time * MS)
                    for term, time in ((one, 1000), (two, 2000))
                ))
                await self.manual(one, time=3000 * MS)

        self.serve(scenario)
        self.assertEqual(
            sorted(solve['time'] for solve in self.stored('daily', DAY)),
            [1000 * MS, 2000 * MS, 3000 * MS],
        )

    def test_free_play(self) -> None:
        """Nothing is written, and the best attempt is still raced."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                await term.request('session.open', kind='daily', options={
                    'date': DAY, 'free_play': True,
                })
                info = await term.wait_for('session.info')
                self.assertEqual(info['race']['time'], 9000 * MS)
                await term.request('attempt.scrambled', clock=0)
                await term.request('attempt.start', clock=0, cause='key')
                await term.request('attempt.stop', clock=2000 * MS)
                info = await term.wait_for('session.info')
                self.assertEqual(info['race']['time'], 2000 * MS)

        (self.solves_directory / 'daily').mkdir()
        save_solves(
            3, DAY, [make_solve(time=9000 * MS)],
            self.solves_directory / 'daily',
        )
        self.serve(scenario)
        self.assertEqual(len(self.stored('daily', DAY)), 1)

    def test_pilot_lost(self) -> None:
        """A client gone in front of the decision loses no attempt."""
        async def scenario(daemon: Daemon) -> None:
            async with self.client() as term:
                await term.request(
                    'session.open', kind='daily', options={'date': DAY},
                )
                await term.request('attempt.scrambled', clock=0)
                await term.request('attempt.start', clock=0, cause='key')
                await term.request('attempt.stop', clock=5)
                await term.wait_for('session.result')
            async with self.client('cast', 'session.') as other:
                solve = await other.wait_for('session.solve')
                self.assertEqual(solve['session'], DAY)
                while daemon.sessions:  # ruff: ignore[async-busy-wait]
                    await asyncio.sleep(0.001)

        self.serve(scenario, pilot_delay=0.05)
        self.assertEqual(len(self.stored('daily', DAY)), 1)


class TestGhost(RaceTestCase):
    """The scramble of a former solve, raced apart."""

    def setUp(self) -> None:
        """Write the solve to race."""
        super().setUp()
        self.reference = make_solve()
        self.key = scramble_to_key(str(self.reference.scramble))
        save_solves(3, '', [self.reference], self.solves_directory)

    async def race(self, term: DaemonClient, time: int) -> dict[str, Any]:
        """
        Solve the scramble on a cube, a fast one.

        Returns:
            What was written down.

        """
        scramble = str(self.reference.scramble)
        solution = str(parse_moves(scramble).transform(invert_moves))
        await turn(term, scramble)
        await term.wait_for('session.state', state='scrambled')
        await turn(term, solution, time)
        self.last = await term.wait_for('session.step', name='PLL')
        await term.wait_for('session.state', state='saving')
        await term.request('attempt.settle', verdict='save')

        return await term.wait_for('session.solve')

    def test_race(self) -> None:
        """The reference joins the attempts, the best one is the ghost."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                await term.request(
                    'session.open', kind='ghost', options={'reference': 1},
                )
                await term.request(
                    'source.attach', device={'name': 'GAN'},
                    facelets=SOLVED_FACELETS_3x3x3,
                )
                info = await term.wait_for('session.info')
                self.assertEqual(info['name'], self.key)
                self.assertEqual(info['race'], {
                    'scramble': str(self.reference.scramble), 'label': '#1',
                    'time': self.reference.time,
                })
                solve = await self.race(term, 10_000 * MS)
                self.assertEqual(solve['counter'], 2)
                self.assertEqual(solve['session'], self.key)
                self.assertEqual(self.last['ghost'], 2608 * MS)

                # Beaten: the attempt is the one to beat from now on
                info = await term.wait_for('session.info')
                self.assertEqual(info['race']['time'], solve['time'])
                await self.race(term, 20_000 * MS)
                self.assertEqual(self.last['ghost'], solve['time'])

        self.serve(scenario)
        stored = self.stored('ghosts', self.key)
        self.assertEqual(stored[0], dict(self.reference.as_save))
        self.assertEqual(len(stored), 3)
        # Apart from the other solves
        self.assertEqual(len(json.loads(
            (self.solves_directory / '3x3x3.json').read_text('utf-8'),
        )), 1)

    def test_nothing_written_before_an_attempt(self) -> None:
        """Looking at a race, or discarding an attempt, leaves no file."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                await term.request(
                    'session.open', kind='ghost', options={'reference': 1},
                )
                await term.request('session.close')

        self.serve(scenario)
        self.assertEqual(self.stored('ghosts', self.key), [])

    def test_refusals(self) -> None:
        """A reference that names nothing opens nothing."""
        save_solves(
            3, '', [self.reference, make_solve(1766883500, moves=None)],
            self.solves_directory,
        )

        async def scenario(daemon: Daemon) -> None:
            async with self.client() as term:
                for reference, code, message in (
                        (7, 'not_found', 'Invalid solve #7'),
                        ('abcdef', 'not_found',
                         'Invalid scramble key abcdef'),
                        (2, 'not_allowed',
                         f'Reference #2 { UNRACEABLE }'),
                ):
                    with (
                            self.subTest(reference),
                            self.assertRaises(ProtocolError) as caught,
                    ):
                        await term.request(
                            'session.open', kind='ghost',
                            options={'reference': reference},
                        )
                    self.assertEqual(caught.exception.code, code)
                    self.assertEqual(str(caught.exception), message)
                self.assertFalse(daemon.sessions)

        self.serve(scenario)


class TestRoutine(RaceTestCase):
    """The steps of a routine say so."""

    def test_flag(self) -> None:
        """Whoever counts the dailies tells them apart."""
        async def scenario(_: Daemon) -> None:
            for kind in ('solve', 'daily'):
                async with self.client() as term:
                    await term.request('session.open', kind=kind, options={
                        'routine': True,
                    })
                    info = await term.wait_for('session.info')
                    self.assertIs(info['routine'], True)  # ruff: ignore[boolean-positional-value-in-call]
                    solve = await self.manual(term)
                    self.assertIs(solve['routine'], True)  # ruff: ignore[boolean-positional-value-in-call]

        self.serve(scenario)

    def test_counter(self) -> None:
        """A solving step counts its own solves."""
        save_solves(3, '', [make_solve()], self.solves_directory)

        async def scenario(_: Daemon) -> None:
            for routine, counter in ((True, 1), (False, 3)):
                async with self.client() as term:
                    await term.request(
                        'session.open', options={'routine': routine},
                    )
                    self.assertEqual(
                        (await self.manual(term))['counter'], counter,
                    )

        self.serve(scenario)
