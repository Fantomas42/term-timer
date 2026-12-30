"""Tests for the daemon, on real connections."""
import asyncio
import json
import re
import tempfile
import time
import unittest
from collections.abc import Awaitable
from collections.abc import Callable
from pathlib import Path
from typing import Any
from typing import cast
from unittest.mock import patch

from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from websockets.asyncio.client import ClientConnection
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed
from websockets.exceptions import InvalidStatus
from websockets.typing import Origin

from term_timer import __version__
from term_timer.client.connection import DaemonClient
from term_timer.client.connection import DaemonGoneError
from term_timer.client.connection import DaemonUnreachableError
from term_timer.client.connection import ServerClient
from term_timer.daemon.server import Daemon
from term_timer.daemon.server import DaemonOptions
from term_timer.daemon.settings import InvalidConfigError
from term_timer.daemon.settings import Settings
from term_timer.daemon.settings import SettingsReader
from term_timer.daemon.solving import SolvingSession
from term_timer.in_out import load_solves
from term_timer.protocol.discovery import read_address
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.frames import encode
from term_timer.tests.test_engine_replay import DEVICE
from term_timer.tests.test_engine_replay import FORMER_PATH
from term_timer.tests.test_engine_replay import ORIGIN
from term_timer.tests.test_engine_replay import SESSION

MS = 1_000_000

SCRAMBLE = "R U R' U'"
SOLUTION = "U R U' R'"

SETTINGS = Settings(
    countdown=0, show_steps=True, method='cf4op', orientation='DF',
    origins=frozenset({'http://localhost:8333'}),
)


class FixedSettings:
    """Settings that never leave the memory."""

    def __init__(self) -> None:
        """Start from the settings of the tests."""
        self.current = SETTINGS
        self.error: InvalidConfigError | None = None

    def reload(self) -> list[str]:
        """
        Stand for reading the configuration again.

        Returns:
            What changed, unless told to fail.

        """
        if self.error is not None:
            raise self.error

        return ['cube.method']


class ServerTestCase(unittest.TestCase):
    """A daemon of its own for each test, in a directory of its own."""

    def setUp(self) -> None:
        """Prepare the directory."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.solves_directory = self.home / 'solves'
        self.solves_directory.mkdir()
        self.settings = FixedSettings()

    def serve(
            self, scenario: Callable[[Daemon], Awaitable[None]],
            **options: Any,  # ruff: ignore[any-type]
    ) -> None:
        """Run a scenario against a daemon, never forever."""
        async def bounded() -> None:
            async with asyncio.timeout(20):
                daemon = Daemon(
                    cast('SettingsReader', self.settings),
                    DaemonOptions(
                        home=self.home, solves=self.solves_directory,
                        **options,
                    ),
                )
                running = asyncio.create_task(daemon.run())
                while read_address(self.home) is None:  # ruff: ignore[async-busy-wait]
                    await asyncio.sleep(0.001)
                try:
                    await scenario(daemon)
                finally:
                    daemon.ask_to_stop()
                    await running
                self.assertIsNone(read_address(self.home))

        asyncio.run(bounded())

    def client(self, name: str = 'term', *topics: str) -> DaemonClient:
        """
        Prepare a client.

        Returns:
            The client, not connected yet.

        """
        return DaemonClient(name, topics, home=self.home)

    @staticmethod
    async def knock(
            hello: str | bytes, daemon: Daemon,
    ) -> int | None:
        """
        Try a first frame.

        Returns:
            The code the connection is closed with, None when it is not.

        """
        async with connect(daemon.address.url) as connection:
            await connection.send(hello)
            try:
                await connection.recv()
            except ConnectionClosed:
                return connection.close_code

        return None

    async def refusal(self, request: Awaitable[Any]) -> str:
        """
        Send a request that is refused.

        Returns:
            The code of the error.

        """
        with self.assertRaises(ProtocolError) as caught:
            await request

        return caught.exception.code


async def turn(client: DaemonClient, moves: str, start: int = 0) -> None:
    """Turn the cube of a client, a move every 100ms of its clock."""
    for index, move in enumerate(moves.split()):
        await client.send(
            'cube.move', move=move, clock=start + index * 100 * MS,
            serial=None,
        )


async def cubed(client: DaemonClient) -> str:
    """
    Open a session on a cube, scrambled.

    Returns:
        The identifier of the session.

    """
    sid = (await client.request(
        'session.open', kind='solve', options={'scramble': SCRAMBLE},
    ))['sid']
    await client.request(
        'source.attach', device={'name': 'GAN'},
        facelets=SOLVED_FACELETS_3x3x3,
    )
    await turn(client, SCRAMBLE)

    return str(sid)


class TestDoor(ServerTestCase):
    """Who comes in, and who does not."""

    def test_hello(self) -> None:
        """A first frame that is no hello closes the connection."""
        async def scenario(daemon: Daemon) -> None:
            hello: dict[str, Any] = {
                'type': 'hello', 'v': 2, 'token': daemon.token,
                'client': {'name': 'x'}, 'topics': [],
            }
            for frame, code in (
                    (hello, None),
                    ({**hello, 'topics': 'cube.'}, 4400),
                    ({**hello, 'client': 'x'}, 4400),
                    ({**hello, 'type': 'request'}, 4400),
                    ({**hello, 'token': 'wrong'}, 4401),
                    ({**hello, 'token': ''}, 4401),
                    ({**hello, 'token': 'é\ud800'}, 4401),
                    ({'type': 'hello', 'v': 2}, 4401),
                    ({**hello, 'token': 3}, 4400),
                    ({**hello, 'v': 1}, 4426),
                    ({**hello, 'v': 3, 'token': ''}, 4426),
            ):
                with self.subTest(frame=ascii(frame)):
                    self.assertEqual(
                        await self.knock(json.dumps(frame), daemon), code,
                    )
            self.assertEqual(await self.knock('not json', daemon), 4400)
            self.assertEqual(await self.knock(b'{}', daemon), 4400)

        self.serve(scenario)

    def test_silence(self) -> None:
        """A connection saying nothing does not stay."""
        async def scenario(daemon: Daemon) -> None:
            async with connect(daemon.address.url) as connection:
                with self.assertRaises(ConnectionClosed):
                    await connection.recv()
                self.assertEqual(connection.close_code, 4400)

        self.serve(scenario, hello_delay=0.05)

    def test_origin(self) -> None:
        """A page of the web is refused before any frame."""
        async def opened(daemon: Daemon, origin: str) -> bool:
            try:
                async with connect(
                        daemon.address.url, origin=Origin(origin),
                ):
                    return True
            except InvalidStatus as error:
                self.assertEqual(error.response.status_code, 403)
                return False

        async def scenario(daemon: Daemon) -> None:
            self.assertTrue(await opened(daemon, 'http://localhost:8333'))
            for origin in (
                    'https://example.com', 'null', 'http://localhost:8334',
                    'http://localhost:8333.example.com',
            ):
                self.assertFalse(await opened(daemon, origin))

        self.serve(scenario)

    def test_only_this_machine(self) -> None:
        """Nobody listens for the network."""
        async def scenario(daemon: Daemon) -> None:
            await asyncio.sleep(0)
            assert daemon.server is not None  # ruff: ignore[assert]
            self.assertEqual(
                [
                    socket.getsockname()[0]
                    for socket in daemon.server.sockets
                ],
                ['127.0.0.1'],
            )

        self.serve(scenario)

    def test_nobody(self) -> None:
        """A daemon missing, or killed, is told apart from a refusal."""
        async def scenario() -> None:
            with self.assertRaises(DaemonUnreachableError):
                await self.client().open()

        asyncio.run(scenario())


class TestSessions(ServerTestCase):
    """A session seen from its clients."""

    def test_whole_solve(self) -> None:
        """A solve on a cube, from the opening to the file."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term, self.client(
                    'cast', 'cube.', 'session.',
            ) as cast_client:
                sid = await cubed(term)
                await term.wait_for('session.state', state='scrambled')
                await turn(term, SOLUTION, 1000 * MS)
                result = await term.wait_for('session.result')
                self.assertEqual(
                    result.pop('solve')['moves'], "U@0 R@100 U'@200 R'@300",
                )
                self.assertEqual(result, {
                    'counter': 1, 'time': 300 * MS,
                    'flag': '', 'saved': True,
                })
                state = await term.wait_for('session.state', state='saving')
                self.assertEqual(
                    state['accepts']['attempt.settle'], ['save', 'discard'],
                )
                self.assertEqual(
                    await term.request('attempt.settle', verdict='save'),
                    {'counter': 2},
                )
                # Told before the answer
                topics = []
                while not term.events.empty():
                    event = term.events.get_nowait()
                    topics.append(event and event['topic'])
                self.assertEqual(topics, [
                    'session.solve', 'session.state', 'session.scramble',
                    'session.state', 'session.progress',
                ][:len(topics)])
                self.assertIn('session.solve', topics)

                # The observer has it all, moves included
                events = []
                while (event := await cast_client.events.get()):
                    events.append(event)
                    if event['topic'] == 'session.solve':
                        break
                self.assertEqual({event['sid'] for event in events}, {sid})
                self.assertEqual({event['src'] for event in events}, {'solve'})
                self.assertEqual(
                    [
                        event['data']['move'] for event in events
                        if event['topic'] == 'cube.move'
                    ],
                    f'{ SCRAMBLE } { SOLUTION }'.split(),
                )
                numbers = [event['seq'] for event in events]
                self.assertEqual(numbers, sorted(set(numbers)))

        self.serve(scenario)
        self.assertEqual(
            [solve.time for solve in load_solves(
                3, '', self.solves_directory,
            )],
            [300 * MS],
        )

    def test_pilot_hears_its_session_only(self) -> None:
        """No topic asked for: the events of the session piloted."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term, self.client('other') as other:
                await cubed(term)
                await term.wait_for('session.state', state='scrambled')
                await other.request('daemon.status')

                self.assertTrue(other.events.empty())

        self.serve(scenario)

    def test_inputs_never_come_back(self) -> None:
        """A source is not told its own moves."""
        async def scenario(_: Daemon) -> None:
            async with self.client('term', 'cube.', 'session.') as term:
                await cubed(term)
                await term.request('daemon.status')
                topics = set()
                while not term.events.empty():
                    event = term.events.get_nowait()
                    topics.add(event and event['topic'])

                self.assertNotIn('cube.move', topics)
                self.assertIn('session.progress', topics)

        self.serve(scenario)

    def test_observer_hears_how_the_cube_stands(self) -> None:
        """One there before the cube is told its state, not its source."""
        async def scenario(_: Daemon) -> None:
            async with self.client('term', 'cube.') as term, self.client(
                    'cast', 'cube.',
            ) as cast_client:
                await cubed(term)
                facelets = await cast_client.wait_for('cube.facelets')
                self.assertEqual(
                    facelets, {'facelets': SOLVED_FACELETS_3x3x3},
                )

                await term.request('daemon.status')
                while not term.events.empty():
                    event = term.events.get_nowait()
                    self.assertNotEqual(
                        event and event['topic'], 'cube.facelets',
                    )

        self.serve(scenario)

    def test_move_told_to_no_one_is_in_the_snapshot(self) -> None:
        """Arriving between a move and the engine misses neither."""
        async def scenario(daemon: Daemon) -> None:
            async with self.client() as term:
                await cubed(term)
                await term.request('daemon.status')
                session = next(iter(daemon.sessions.values()))
                async with session.lock:
                    await term.send('cube.move', move='F', clock=10**12)
                    while not session.passing:  # ruff: ignore[async-busy-wait]
                        await asyncio.sleep(0)
                    async with self.client('cast') as cast_client:
                        early = cast_client.welcome['sessions'][0]

                await term.request('daemon.status')
                self.assertEqual(session.passing, '')
                async with self.client('late') as late_client:
                    late = late_client.welcome['sessions'][0]

                self.assertEqual(
                    early['snapshot']['cube.facelets'],
                    late['snapshot']['cube.facelets'],
                )

        self.serve(scenario)

    def test_manual_solve(self) -> None:
        """Keys only, and the time in the answer."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                await term.request('session.open')
                await term.request('attempt.scrambled', clock=0)
                await term.request('attempt.start', clock=5, cause='key')
                self.assertEqual(
                    await term.request('attempt.stop', clock=2005),
                    {'time': 2000, 'flag': ''},
                )
                await term.request('attempt.settle', verdict='dnf')
                await term.request('attempt.skip')
                await term.request('session.close')
                self.assertEqual(
                    await term.wait_for('session.end'),
                    {'reason': 'closed'},
                )

        self.serve(scenario)

    def test_misfire(self) -> None:
        """A stop timing nothing answers nothing."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                await cubed(term)
                await term.request('attempt.start', clock=5)
                self.assertEqual(
                    await term.request('attempt.stop', clock=9), {},
                )
                self.assertEqual(
                    (await term.wait_for('session.cancel'))['reason'],
                    'misfire',
                )

        self.serve(scenario)

    def test_refusals(self) -> None:
        """Every refusal has its code, and changes nothing."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term, self.client('other') as other:
                ask, refused = term.request, self.refusal

                self.assertEqual(
                    await refused(ask('session.fly')), 'unknown_command',
                )
                self.assertEqual(
                    await refused(ask('attempt.skip')), 'unknown_session',
                )
                self.assertEqual(
                    await refused(ask('session.open', kind='chess')),
                    'bad_request',
                )
                self.assertEqual(
                    await refused(ask('session.open', options=[])),
                    'bad_request',
                )
                sid = (await ask('session.open'))['sid']
                for expected, request in (
                        ('not_pilot', other.request('attempt.skip', sid=sid)),
                        ('not_pilot', other.request('session.close', sid=sid)),
                        ('not_pilot',
                         other.request('source.detach', sid=sid)),
                        ('pilot_taken',
                         other.request('session.pilot', sid=sid)),
                        ('unknown_session',
                         other.request('session.pilot', sid='zz')),
                        ('wrong_state', ask('attempt.start', clock=0)),
                        ('wrong_state', ask('source.detach')),
                        ('bad_request', ask('attempt.scrambled')),
                        ('bad_request',
                         ask('attempt.scrambled', clock='now')),
                        ('bad_request', ask('source.attach', facelets='U')),
                        ('busy', ask('daemon.stop')),
                ):
                    with self.subTest(expected=expected):
                        self.assertEqual(await refused(request), expected)

                await other.request(
                    'source.attach', sid=sid, facelets=SOLVED_FACELETS_3x3x3,
                )
                self.assertEqual(
                    await refused(ask(
                        'source.attach', facelets=SOLVED_FACELETS_3x3x3,
                    )),
                    'source_taken',
                )
                self.assertEqual(
                    await refused(ask('attempt.scrambled', clock=0)),
                    'not_allowed',
                )

                await ask('session.open')
                self.assertEqual(
                    await refused(ask('attempt.skip')), 'bad_request',
                )
                await ask('attempt.skip', sid=sid)

        self.serve(scenario)

    def test_refused_inputs(self) -> None:
        """An input refused is answered with no number."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term, self.client('other') as other:
                sid = await cubed(term)
                await other.send('cube.move', move='R', clock=1)
                await term.send('cube.move', move='Q', clock=1)
                await term.send('session.state', state='solving')
                await term.opened.send('[]')
                await term.opened.send('{"type": "event"}')
                await other.opened.send(json.dumps({
                    'type': 'input', 'topic': 'cube.move', 'sid': sid,
                    'data': {'move': 'R', 'clock': 1},
                }))
                await term.request('daemon.status')
                await other.request('daemon.status')

                self.assertEqual(
                    [frame['error']['code'] for frame in term.refusals],
                    ['bad_request'] * 4,
                )
                self.assertEqual(
                    [frame['error']['code'] for frame in other.refusals],
                    ['unknown_session', 'not_source'],
                )
                self.assertIsNone(term.refusals[0]['id'])

        self.serve(scenario)

    def test_bug(self) -> None:
        """A bug is answered, and the daemon goes on."""
        async def scenario(daemon: Daemon) -> None:
            async with self.client() as term:
                with (
                        patch.object(
                            daemon, 'find', side_effect=KeyError('bug'),
                        ),
                        self.assertLogs('term_timer.hosting', 'ERROR'),
                ):
                    self.assertEqual(
                        await self.refusal(term.request('attempt.skip')),
                        'internal',
                    )
                await term.request('daemon.status')

        self.serve(scenario)

    def test_command_that_is_no_name(self) -> None:
        """It is refused, and the connection stays."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                commands: tuple[object, ...] = (['x'], {}, None, 3)
                for command in commands:
                    with self.subTest(command=command):
                        self.assertEqual(
                            await self.refusal(
                                term.request(cast('str', command)),
                            ),
                            'bad_request',
                        )
                await term.request('sessions.list')

        self.serve(scenario)

    def test_half_a_character(self) -> None:
        """What cannot be written in UTF-8 disconnects nobody."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term, self.client(
                    'cast', 'cube.',
            ) as cast_client:
                await cubed(term)
                await term.send('cube.hardware', hardware_name='\ud83d')
                data = await cast_client.wait_for('cube.hardware')
                self.assertEqual(data['hardware_name'], '\ud83d')

        self.serve(scenario)

    def test_opening_refused(self) -> None:
        """A session that cannot open leaves nothing behind."""
        async def scenario(daemon: Daemon) -> None:
            async with self.client() as term:
                with patch.object(
                        SolvingSession, 'open',
                        side_effect=ProtocolError('storage_failed', 'No'),
                ):
                    self.assertEqual(
                        await self.refusal(
                            term.request('session.open', kind='solve'),
                        ),
                        'storage_failed',
                    )
                self.assertEqual(daemon.sessions, {})

        self.serve(scenario)

    def test_connection_lost_while_asking(self) -> None:
        """A request sent on a closed connection tells it is gone."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                with (
                        patch.object(
                            term.opened, 'send',
                            side_effect=ConnectionClosed(None, None),
                        ),
                        self.assertRaises(DaemonGoneError),
                ):
                    await term.request('daemon.status')
                self.assertEqual(term.waiting, {})

        self.serve(scenario)

    def test_welcome_refused(self) -> None:
        """What answers without being a daemon is let go."""
        async def scenario(_: Daemon) -> None:
            term = self.client()
            with (
                    patch(
                        'term_timer.client.connection.decode',
                        side_effect=ProtocolError('bad_request', 'No'),
                    ),
                    self.assertRaises(DaemonUnreachableError),
            ):
                await term.open()
            self.assertIsNotNone(term.connection)
            self.assertIsNotNone(term.opened.close_code)

        self.serve(scenario)

    def test_late_answer(self) -> None:
        """An answer nobody waits for any more is dropped."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                future = asyncio.get_running_loop().create_future()
                future.cancel()
                term.waiting[99] = future
                term.sort({'type': 'answer', 'id': 99})
                self.assertEqual(term.waiting, {})
                self.assertEqual(list(term.refusals), [])

        self.serve(scenario)

    def test_nowhere_to_connect(self) -> None:
        """Each connection says where it goes, on one clock."""
        async def scenario() -> None:
            with self.assertRaises(NotImplementedError):
                await ServerClient('test').open()

        asyncio.run(scenario())
        before = time.monotonic_ns()
        self.assertGreaterEqual(ServerClient.clock(), before)


class TestSameSolve(ServerTestCase):
    """The daemon writes the file version 1 writes."""

    def test_recorded_solve(self) -> None:
        """The solve of the benchmarks, through a real connection."""
        former = json.loads(FORMER_PATH.read_text('utf-8'))['solved']

        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                await term.request('session.open', options={
                    'session': SESSION,
                    'scramble': json.loads(former['file'])[0]['scramble'],
                })
                await term.request(
                    'source.attach', device={'name': DEVICE},
                    facelets=SOLVED_FACELETS_3x3x3,
                )
                for timed_move in former['moves'].split():
                    move, clock = timed_move.split('@')
                    await term.send(
                        'cube.move', move=move, clock=ORIGIN + int(clock),
                    )
                # Settled by the gesture of the recording
                await term.wait_for('session.solve')

        self.serve(scenario)

        written = (
            self.solves_directory / f'3x3x3-{ SESSION }.json'
        ).read_text('utf-8')
        # The second it was solved at is the only difference
        self.assertEqual(
            re.sub(r'"date": \d+', '"date": 0', written), former['file'],
        )
        self.assertEqual(json.loads(written)[0]['time'], 27_300_000_000)


class TestLosses(ServerTestCase):
    """Clients come and go, solves stay."""

    def test_killed_in_front_of_the_decision(self) -> None:
        """A client killed finds its solve and its session again."""
        async def scenario(_: Daemon) -> None:
            term = self.client()
            await term.open()
            sid = await cubed(term)
            await turn(term, SOLUTION, 1000 * MS)
            await term.wait_for('session.state', state='saving')
            # No goodbye: the socket is cut
            term.opened.transport.abort()

            async with self.client('back') as back:
                session = back.welcome['sessions'][0]
                snapshot = session['snapshot']
                self.assertEqual(session['sid'], sid)
                self.assertEqual(
                    snapshot['session.state']['state'], 'saving',
                )
                self.assertEqual(
                    snapshot['session.result']['time'], 300 * MS,
                )
                self.assertEqual(
                    snapshot['session.scramble']['scramble'], SCRAMBLE,
                )

                while True:
                    try:
                        summary = await back.request(
                            'session.pilot', sid=sid,
                        )
                        break
                    except ProtocolError as error:
                        self.assertEqual(error.code, 'pilot_taken')
                self.assertEqual(
                    summary['snapshot']['session.info']['pilot']['name'],
                    'back',
                )
                await back.request('attempt.settle', verdict='save')

        self.serve(scenario)
        self.assertEqual(
            len(load_solves(3, '', self.solves_directory)), 1,
        )

    def test_abandoned(self) -> None:
        """Nobody comes back: the solve is kept, the session ends."""
        async def scenario(daemon: Daemon) -> None:
            async with self.client('cast', 'session.') as cast_client:
                async with self.client() as term:
                    await cubed(term)
                    await turn(term, SOLUTION, 1000 * MS)
                    await term.wait_for('session.state', state='saving')
                self.assertEqual(
                    await cast_client.wait_for('session.end'),
                    {'reason': 'abandoned'},
                )
                self.assertEqual(daemon.sessions, {})

        self.serve(scenario, pilot_delay=0.05)
        self.assertEqual(
            len(load_solves(3, '', self.solves_directory)), 1,
        )

    def test_released(self) -> None:
        """A session is handed over from one client to another."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term, self.client('other') as other:
                sid = (await term.request('session.open'))['sid']
                await term.request('session.release')
                self.assertEqual(
                    await self.refusal(
                        term.request('attempt.skip', sid=sid),
                    ),
                    'not_pilot',
                )
                await other.request('session.pilot', sid=sid)
                await other.request('attempt.skip')

        self.serve(scenario)

    def test_source_lost(self) -> None:
        """The cube of another client goes, the session waits."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                sid = (await term.request('session.open'))['sid']
                async with self.client('bridge') as bridge:
                    await bridge.request(
                        'source.attach', sid=sid,
                        facelets=SOLVED_FACELETS_3x3x3,
                    )
                link = await term.wait_for('cube.link')
                self.assertEqual(
                    link, {'connected': False, 'reason': 'lost'},
                )
                state = await term.wait_for('session.state')
                self.assertEqual(state['state'], 'init')
                await term.request('source.detach')
                state = await term.wait_for(
                    'session.state', state='scrambling',
                )
                self.assertIn('attempt.scrambled', state['accepts'])

        self.serve(scenario)

    def test_slow_client(self) -> None:
        """A client reading nothing is dropped, the others go on."""
        async def scenario(daemon: Daemon) -> None:
            async with self.client() as term:
                await cubed(term)
                # Raw, for nothing to read on its behalf
                async with connect(
                        daemon.address.url, max_queue=1,
                ) as deaf:
                    await self.greet(deaf, daemon, ['cube.'])
                    for index in range(400):
                        await term.send(
                            'cube.hardware', index=index, load='x' * 60_000,
                        )
                    status = await term.request('daemon.status')

                    self.assertEqual(
                        [client['name'] for client in status['clients']],
                        ['term'],
                    )
                    with self.assertRaises(ConnectionClosed):
                        while True:
                            await deaf.recv()
                    self.assertIn(deaf.close_code, {4408, 1006})

        with self.assertLogs('term_timer.hosting.clients', 'WARNING') as log:
            self.serve(scenario, queue_size=50)
        self.assertIn('too slow', log.output[0])

    def test_merged_topics(self) -> None:
        """Of a gyroscope, a late client reads the last value only."""
        async def scenario(daemon: Daemon) -> None:
            async with self.client() as term, self.client(
                    'cast', 'cube.',
            ) as cast_client:
                await cubed(term)
                await cast_client.wait_for('cube.move', move="U'")
                client = daemon.clients[cast_client.cid]
                for index in range(500):
                    client.tell(f'{{"type":"x","n":{ index }}}', 'gyro')
                client.tell('{"type":"y"}')
                self.assertEqual(len(client.queue), 2)
                await client.flush(1)

        self.serve(scenario, queue_size=10)

    @staticmethod
    async def greet(
            connection: ClientConnection, daemon: Daemon, topics: list[str],
    ) -> None:
        """Say hello by hand."""
        await connection.send(json.dumps({
            'type': 'hello', 'v': 2, 'token': daemon.token,
            'client': {'name': 'deaf'}, 'topics': topics,
        }))
        await connection.recv()


class TestQueries(ServerTestCase):
    """What is asked outside any session."""

    def test_solves(self) -> None:
        """The solves come as they are stored, page by page."""
        stored = [
            {'date': rank, 'time': rank * MS, 'scramble': 'R U'}
            for rank in range(1, 6)
        ]
        (self.solves_directory / '3x3x3-soir.json').write_text(
            json.dumps(stored), 'utf-8',
        )
        (self.solves_directory / '2x2x2.json').write_text('{', 'utf-8')

        async def scenario(_: Daemon) -> None:
            async with self.client() as term:
                self.assertEqual(
                    await term.request('solves.list', session='soir'),
                    {'total': 5, 'solves': stored},
                )
                self.assertEqual(
                    await term.request(
                        'solves.list', session='soir', offset=3, limit=1,
                    ),
                    {'total': 5, 'solves': stored[3:4]},
                )
                self.assertEqual(
                    await term.request('solves.list'),
                    {'total': 0, 'solves': []},
                )
                for args, code in (
                        ({'session': '../secret'}, 'bad_request'),
                        ({'limit': 0}, 'bad_request'),
                        ({'cube_size': 2}, 'storage_failed'),
                ):
                    with self.subTest(args), self.assertRaises(
                            ProtocolError,
                    ) as refusal:
                        await term.request('solves.list', **args)
                    self.assertEqual(refusal.exception.code, code)

        self.serve(scenario)


class TestDaemonCommands(ServerTestCase):
    """The daemon about itself."""

    def test_status(self) -> None:
        """A client knows who is there."""
        async def scenario(daemon: Daemon) -> None:
            async with self.client('term', 'cube.') as term:
                sid = (await term.request(
                    'session.open', options={'session': 'soir'},
                ))['sid']
                status = await term.request('daemon.status')

                self.assertEqual(status['build'], daemon.build)
                party = {'cid': term.cid, 'name': 'term'}
                self.assertEqual(status['sessions'], [{
                    'sid': sid, 'kind': 'solve', 'name': 'soir',
                    'state': 'scrambling', 'pilot': party, 'source': None,
                }])
                [client] = status['clients']
                self.assertGreaterEqual(
                    client.pop('connected'), status['started'],
                )
                self.assertEqual(client, {
                    **party, 'version': __version__, 'topics': ['cube.'],
                })
                self.assertFalse(term.outdated)
                term.welcome['server']['build'] = 'older'
                self.assertTrue(term.outdated)

        self.serve(scenario)

    def test_status_of_a_source(self) -> None:
        """The client holding the cube is told, with its cube."""
        async def scenario(_daemon: Daemon) -> None:
            async with self.client() as term:
                await cubed(term)
                [session] = (await term.request('daemon.status'))['sessions']

                self.assertEqual(session['source'], {
                    'cid': term.cid, 'name': 'term', 'device': 'GAN',
                })

        self.serve(scenario)

    def test_status_of_a_vague_client(self) -> None:
        """A version that is missing or no text never closes the door."""
        async def scenario(daemon: Daemon) -> None:
            for client in ({'name': 'x'}, {'name': 'x', 'version': 3}):
                with self.subTest(client=client):
                    self.assertIsNone(await self.knock(encode({
                        'type': 'hello', 'v': 2, 'token': daemon.token,
                        'client': client, 'topics': [],
                    }), daemon))

        self.serve(scenario)

    def test_reload(self) -> None:
        """Everyone is told, unless the configuration is wrong."""
        async def scenario(_: Daemon) -> None:
            async with self.client() as term, self.client('other') as other:
                self.assertEqual(
                    await term.request('daemon.reload'),
                    {'changed': ['cube.method']},
                )
                self.assertEqual(
                    await other.wait_for('daemon.reloaded'),
                    {'changed': ['cube.method']},
                )
                self.settings.error = InvalidConfigError('line 3')
                self.assertEqual(
                    await self.refusal(term.request('daemon.reload')),
                    'invalid_config',
                )

        self.serve(scenario)

    def test_stop(self) -> None:
        """Every client is told why, and whether it comes back."""
        async def scenario(_: Daemon) -> None:
            term, other = self.client(), self.client('other', 'session.')
            await term.open()
            await other.open()
            await cubed(term)
            await turn(term, SOLUTION, 1000 * MS)
            await term.wait_for('session.state', state='saving')
            self.assertEqual(
                await self.refusal(other.request('daemon.stop')), 'busy',
            )
            self.assertEqual(
                await other.request('daemon.stop', force=True, restart=True),
                {},
            )
            self.assertEqual(
                await other.wait_for('daemon.stopping'), {'restart': True},
            )
            self.assertEqual(
                await other.wait_for('session.end'), {'reason': 'stopped'},
            )
            self.assertIsNone(await other.events.get())
            self.assertEqual(other.opened.close_code, 4410)
            with self.assertRaises(DaemonGoneError):
                await term.request('daemon.status')
            with self.assertRaises(DaemonGoneError):
                await term.wait_for('nothing')

        self.serve(scenario)
        self.assertEqual(
            len(load_solves(3, '', self.solves_directory)), 1,
        )
