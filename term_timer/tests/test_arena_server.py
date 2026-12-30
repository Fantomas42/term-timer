"""Tests for the arena, on real connections."""
import ast
import asyncio
import ssl
import time
import unittest
from collections.abc import Awaitable
from collections.abc import Callable
from pathlib import Path
from typing import Any
from typing import Final
from unittest.mock import Mock
from unittest.mock import patch

from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.solver import facelets_to_facelets_algorithm
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from term_timer import arena as package
from term_timer.arena.bot import Bot
from term_timer.arena.server import Arena
from term_timer.arena.server import ArenaOptions
from term_timer.client.arena import ArenaClient
from term_timer.client.arena import ArenaEndedError
from term_timer.client.arena import ArenaGoneError
from term_timer.client.arena import ArenaUnreachableError
from term_timer.engine.room import Kind
from term_timer.protocol.frames import CloseCode
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.frames import decode
from term_timer.protocol.frames import encode
from term_timer.protocol.identity import Identity
from term_timer.protocol.invitation import Invitation
from term_timer.tests.relay import Relay
from term_timer.tests.relay import Way

LOCALHOST: Final = '127.0.0.1'

# As short as they can be, the inspection being patched
RULES: Final = {'matches': 1, 'countdown': 0.2, 'pause': 0}

MS: Final = 1_000_000


class ArenaTestCase(unittest.TestCase):
    """An arena of its own for each test."""

    def setUp(self) -> None:
        """Let an inspection be shorter than a human could follow."""
        shortest = patch('term_timer.engine.room.SHORTEST_COUNTDOWN', 0)
        shortest.start()
        self.addCleanup(shortest.stop)

    def serve(
            self, scenario: Callable[[Arena], Awaitable[None]],
            **options: Any,  # ruff: ignore[any-type]
    ) -> None:
        """Run a scenario against an arena, never forever."""
        async def bounded() -> None:
            async with asyncio.timeout(10):
                arena = Arena(ArenaOptions(**{
                    'host': LOCALHOST, 'address': LOCALHOST, 'port': 0,
                    **options,
                }))
                await arena.start()
                running = asyncio.create_task(arena.run())
                try:
                    await scenario(arena)
                finally:
                    arena.ask_to_stop()
                    await running
                self.assertEqual(arena.guests, {})
                self.assertEqual(arena.present, {})
                self.assertEqual(arena.sessions, {})

        asyncio.run(bounded())

    @staticmethod
    def client(
            arena: Arena, player: str = 'Ann', *,
            identity: Identity | None = None,
            **options: Any,  # ruff: ignore[any-type]
    ) -> ArenaClient:
        """
        Prepare a client.

        Returns:
            The client, not connected yet.

        """
        # The cubes as well, for what is held back to be seen missing
        options.setdefault('topics', ('',))

        return ArenaClient(
            'test', Invitation(
                LOCALHOST, arena.port, '', arena.certificate.fingerprint,
            ),
            identity or Identity.generate(), player=player, **options,
        )

    def host(
            self, arena: Arena,
            **options: Any,  # ruff: ignore[any-type]
    ) -> ArenaClient:
        """
        Prepare the client of who started the arena.

        Returns:
            The client, not connected yet.

        """
        return self.client(arena, 'Host', token=arena.token, **options)

    async def refusal(self, request: Awaitable[Any]) -> str:
        """
        Send a request that is refused.

        Returns:
            The code of the error.

        """
        with self.assertRaises(ProtocolError) as caught:
            await request

        return caught.exception.code


async def plug(client: ArenaClient) -> None:
    """Give a player a solved cube."""
    await client.request(
        'source.attach', device={'name': 'GAN\x1b[0m', 'mac_address': 'AB'},
        facelets=SOLVED_FACELETS_3x3x3,
    )


async def turn(client: ArenaClient, source: str, target: str) -> None:
    """Turn the cube of a player from a state to another, in no time."""
    if source == target:
        return
    for move in facelets_to_facelets_algorithm(source, target):
        await client.send(
            'cube.move', move=str(move), clock=client.clock(), serial=None,
        )


def heard(client: ArenaClient) -> list[tuple[str, str]]:
    """
    Read what a client was told, without waiting.

    Returns:
        The session and the topic of each event.

    """
    events = []
    while not client.events.empty():
        event = client.events.get_nowait()
        if event is not None:
            events.append((event['sid'], event['topic']))

    return events


async def gone(client: ArenaClient) -> int | None:
    """
    Wait for a connection to be closed.

    Returns:
        The code it is closed with.

    """
    while await client.events.get() is not None:
        continue

    return client.opened.close_code


class TestArenaAlone(unittest.TestCase):
    """What the arena is made of."""

    def test_no_daemon(self) -> None:
        """The arena knows nothing of the daemon, nor of its files."""
        for path in Path(str(package.__file__)).parent.glob('*.py'):
            with self.subTest(path.name):
                modules = [
                    node.module or ''
                    for node in ast.walk(ast.parse(path.read_text('utf-8')))
                    if isinstance(node, ast.ImportFrom)
                ]
                self.assertFalse([
                    module for module in modules
                    if module.startswith('term_timer.daemon')
                ])


class TestArenaDoor(ArenaTestCase):
    """Who comes in, and who does not."""

    async def knock(
            self, arena: Arena, hello: dict[str, Any],
            answer: Callable[[str], dict[str, Any]],
    ) -> int | None:
        """
        Go through the door by hand.

        Returns:
            The code the connection is closed with, None when it is not.

        """
        secrecy = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        secrecy.check_hostname = False
        secrecy.verify_mode = ssl.CERT_NONE
        async with connect(
                f'wss://{ LOCALHOST }:{ arena.port }/', ssl=secrecy,
        ) as connection:
            await connection.send(encode(hello))
            try:
                challenge = decode(await connection.recv())
                self.assertEqual(challenge['type'], 'challenge')
                await connection.send(encode(answer(challenge['nonce'])))
                welcome = decode(await connection.recv())
                self.assertEqual(welcome['type'], 'welcome')
            except ConnectionClosed:
                return connection.close_code

        return None

    def test_proof(self) -> None:
        """A player holds the key they show, for this very arena."""
        async def scenario(arena: Arena) -> None:
            ann, bob = Identity.generate(), Identity.generate()
            whole = arena.certificate.fingerprint
            hello: dict[str, Any] = {
                'type': 'hello', 'v': 2, 'client': {'name': 'x'},
                'topics': [], 'identity': {
                    'key': ann.public.text, 'name': 'Ann', 'kind': 'human',
                },
            }

            def proof(
                    identity: Identity, fingerprint: str = whole,
                    kind: str = 'proof',
            ) -> Callable[[str], dict[str, Any]]:
                return lambda nonce: {
                    'type': kind,
                    'signature': identity.prove(nonce, fingerprint),
                }

            anonymous = {**hello, 'identity': None}
            for frame, answer, code in (
                    (hello, proof(ann), None),
                    (hello, proof(bob), 4401),
                    (hello, proof(ann, '0' * 64), 4401),
                    (hello, proof(ann, kind='request'), 4400),
                    (hello, lambda _nonce: {'type': 'proof'}, 4400),
                    (anonymous, proof(ann), 4400),
                    ({**hello, 'v': 3}, proof(ann), 4426),
                    ({**hello, 'token': 'wrong'}, proof(ann), 4401),
                    ({**hello, 'token': arena.token}, proof(ann), None),
            ):
                with self.subTest(frame=frame, code=code):
                    self.assertEqual(
                        await self.knock(arena, frame, answer), code,
                    )

        self.serve(scenario)

    def test_silent(self) -> None:
        """Whoever does not answer the challenge holds no place."""
        async def scenario(arena: Arena) -> None:
            client = self.client(arena)
            with (
                patch.object(Identity, 'prove', side_effect=TimeoutError),
                self.assertRaises(ArenaUnreachableError),
            ):
                await client.open()
            self.assertEqual(arena.guests, {})

        self.serve(scenario, hello_delay=0.2)

    def test_other_arena(self) -> None:
        """Another certificate is refused, before anything is said."""
        async def scenario(arena: Arena) -> None:
            client = ArenaClient(
                'test', Invitation(LOCALHOST, arena.port, '', '0' * 32),
                Identity.generate(), player='Ann',
            )
            with (
                patch.object(client, 'introduce') as said,
                self.assertRaisesRegex(ArenaEndedError, 'certificate'),
            ):
                await client.open()
            said.assert_not_called()

        self.serve(scenario)

    def test_nobody(self) -> None:
        """No arena behind the address is said."""
        client = ArenaClient(
            'test', Invitation(LOCALHOST, 1, 'K7QM', '0' * 32),
            Identity.generate(), player='Ann',
        )
        with self.assertRaisesRegex(ArenaEndedError, '127.0.0.1:1'):
            asyncio.run(client.open())

    def test_welcome(self) -> None:
        """The welcome says nothing of the room."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host:
                await host.request('room.open')
                async with self.client(arena) as ann:
                    self.assertEqual(ann.welcome['sessions'], [])
                    self.assertEqual(
                        ann.welcome['server']['role'], 'arena',
                    )
                    self.assertFalse(ann.outdated)

        self.serve(scenario)

    def test_port_taken(self) -> None:
        """Another port does when the usual one is busy."""
        async def scenario(arena: Arena) -> None:
            other = Arena(ArenaOptions(host=LOCALHOST, port=arena.port))
            with self.assertLogs('term_timer.arena.server', 'WARNING'):
                await other.start()
            self.assertNotIn(other.port, {0, arena.port})
            other.ask_to_stop()
            await other.run()

        self.serve(scenario)


class TestArenaRoom(ArenaTestCase):
    """Who is in the room, and what they may do."""

    def test_open(self) -> None:
        """Who started the arena opens its room, once."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host, self.client(arena) as ann:
                for client, args, code in (
                        (ann, {}, 'not_allowed'),
                        (host, {'rules': {'matches': 0}}, 'bad_request'),
                        (host, {'role': 'x'}, 'bad_request'),
                        (host, {'options': {'method': 'x'}}, 'bad_request'),
                ):
                    self.assertEqual(await self.refusal(
                        client.request('room.open', **args),
                    ), code)
                    self.assertIsNone(arena.room)
                self.assertEqual(await self.refusal(
                    ann.request('room.join', room='K7QM'),
                ), 'not_found')

                opened = await host.request(
                    'room.open', name='Noël', rules=RULES,
                )
                self.assertEqual(
                    await self.refusal(host.request('room.open')), 'busy',
                )
            invitation = Invitation.read(opened['invitation'])
            self.assertEqual(invitation.room, opened['room'])
            self.assertEqual(invitation.port, arena.port)
            state = opened['snapshot']['room.state']
            self.assertEqual(state['name'], 'Noël')
            self.assertEqual(state['host'], host.identity.public.player)
            self.assertEqual(state['rules']['matches'], 1)
            session, = opened['sessions']
            self.assertEqual(session['sid'], opened['sid'])
            self.assertEqual(session['src'], 'match')
            self.assertEqual(
                session['snapshot']['session.info']['options'],
                {'orientation': 'UF', 'method': 'cf4op'},
            )
            self.assertEqual(
                session['snapshot']['session.info']['pilot'],
                {'cid': host.cid, 'name': 'Host'},
            )

        self.serve(scenario)

    def test_join(self) -> None:
        """The code opens the room, and coming twice changes nothing."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host, self.client(arena) as ann:
                code = (await host.request('room.open'))['room']
                self.assertEqual(await self.refusal(
                    ann.request('room.join', room='XXXX'),
                ), 'not_found')
                self.assertEqual(
                    await self.refusal(ann.request('room.ready')),
                    'not_found',
                )
                self.assertEqual(heard(ann), [])

                watching = await ann.request(
                    'room.join', room=code.lower(), role='spectator',
                )
                self.assertIsNone(watching['sid'])
                self.assertEqual(len(watching['sessions']), 1)
                self.assertEqual(
                    await self.refusal(plug(ann)), 'unknown_session',
                )
                self.assertEqual(
                    await self.refusal(ann.request('room.ready')),
                    'not_allowed',
                )

                playing = await ann.request('room.join', room=code)
                self.assertEqual(len(playing['sessions']), 2)
                await plug(ann)
                again = await ann.request('room.join', room=code)
                self.assertEqual(again['sid'], playing['sid'])
                # The cube is still there
                await ann.request('room.ready', ready=True)

        self.serve(scenario)

    def test_ready(self) -> None:
        """Being ready takes a cube, and a clock."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host:
                await host.request('room.open')
                self.assertEqual(
                    await self.refusal(host.request('room.ready')),
                    'not_allowed',
                )
                await plug(host)
                await host.request('room.ready')

        self.serve(scenario)

    def test_silent_clock(self) -> None:
        """A client that never told its time is not ready."""
        async def scenario(arena: Arena) -> None:
            host = self.host(arena)
            with patch.object(ArenaClient, 'send'):
                async with host:
                    await host.request('room.open')
                    await plug(host)
                    self.assertEqual(
                        await self.refusal(host.request('room.ready')),
                        'not_allowed',
                    )

        self.serve(scenario)

    def test_clock(self) -> None:
        """The offset of a clock is known, and followed."""
        async def scenario(arena: Arena) -> None:
            ahead = 3600 * 1000 * MS
            with patch.object(
                    ArenaClient, 'clock',
                    staticmethod(lambda: time.monotonic_ns() + ahead),
            ):
                async with self.host(arena) as host:
                    await host.request('room.open')
                    guest = arena.guests[host.cid]
                    while guest.clock.count < 10:  # ruff: ignore[async-busy-wait]
                        await asyncio.sleep(0.01)
                    self.assertIsNotNone(arena.room)
                    if arena.room is not None:
                        offset = arena.room.members[guest.player].offset or 0
                        self.assertAlmostEqual(
                            offset / MS, ahead / MS, delta=20,
                        )
                    await host.send('clock.tell', ping=99, clock=0)
                    await host.request('room.leave')
                    self.assertEqual(
                        host.refusals[0]['error']['code'], 'bad_request',
                    )

        self.serve(scenario, clock_period=0.05)

    def test_first_exchanges(self) -> None:
        """Eight exchanges come at once, without waiting for the period."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host:
                await host.request('room.open')
                clock = arena.guests[host.cid].clock
                async with asyncio.timeout(3):
                    while len(clock.exchanges) < 8:  # ruff: ignore[async-busy-wait]
                        await asyncio.sleep(0.01)
                self.assertEqual(clock.count, 8)

        self.serve(scenario, clock_period=60)

    def test_others_session(self) -> None:
        """Nobody plays with the cube of another, nor ends a session."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host, self.client(arena) as ann:
                opened = await host.request('room.open')
                await ann.request('room.join', room=opened['room'])
                sid = opened['sid']
                self.assertEqual(await self.refusal(ann.request(
                    'source.attach', sid=sid, device={},
                    facelets=SOLVED_FACELETS_3x3x3,
                )), 'not_pilot')
                self.assertEqual(await self.refusal(
                    ann.request('attempt.stop', sid=sid, clock=1),
                ), 'not_pilot')
                for command in (
                        'session.pilot', 'session.release', 'session.close',
                        'attempt.skip',
                ):
                    with self.subTest(command=command):
                        self.assertEqual(await self.refusal(
                            host.request(command, sid=sid),
                        ), 'not_allowed')
                self.assertEqual(await self.refusal(
                    host.request('session.open', kind='solve'),
                ), 'unknown_command')

        self.serve(scenario)

    def test_leave(self) -> None:
        """Whoever leaves hears nothing more, and may come back."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host, self.client(arena) as ann:
                code = (await host.request('room.open'))['room']
                joined = await ann.request('room.join', room=code)
                await ann.request('room.leave')
                self.assertIn((joined['sid'], 'session.end'), heard(ann))
                await plug(host)
                self.assertEqual(
                    await self.refusal(ann.request('room.leave')),
                    'not_found',
                )
                self.assertEqual(heard(ann), [])
                self.assertEqual(len(arena.sessions), 1)

                back = await ann.request('room.join', room=code)
                self.assertNotEqual(back['sid'], joined['sid'])

        self.serve(scenario)

    def test_remove(self) -> None:
        """The host removes someone, whose connection closes."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host, self.client(arena) as ann:
                code = (await host.request('room.open'))['room']
                await ann.request('room.join', room=code)
                player = ann.identity.public.player
                for client, target, error in (
                        (ann, host.identity.public.player, 'not_host'),
                        (host, host.identity.public.player, 'not_allowed'),
                        (host, 'nobody', 'not_found'),
                ):
                    self.assertEqual(await self.refusal(
                        client.request('room.remove', player=target),
                    ), error)
                await host.request('room.remove', player=player)
                self.assertEqual(await gone(ann), 4403)
                self.assertEqual(len(arena.sessions), 1)

        self.serve(scenario)

    def test_remove_as_they_turn(self) -> None:
        """A move heard with the removal does not hide the reason."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host, self.client(arena) as ann:
                code = (await host.request('room.open'))['room']
                await ann.request('room.join', room=code)
                await plug(ann)
                player = ann.identity.public.player
                *_, there = arena.clients.values()
                close = there.close

                async def close_later(reason: CloseCode) -> None:
                    # The move is heard before the connection closes
                    await ann.send(
                        'cube.move', move='U', clock=ann.clock(),
                        serial=None,
                    )
                    await asyncio.sleep(0.1)
                    await close(reason)

                with patch.object(there, 'close', close_later):
                    await host.request('room.remove', player=player)
                    self.assertEqual(await gone(ann), CloseCode.REMOVED)

        self.serve(scenario)

    def test_seat(self) -> None:
        """A seat is kept, and belongs to a key."""
        async def scenario(arena: Arena) -> None:
            identity = Identity.generate()
            async with self.host(arena) as host:
                code = (await host.request('room.open'))['room']
                async with self.client(arena, identity=identity) as first:
                    sid = (await first.request(
                        'room.join', room=code,
                    ))['sid']
                    await plug(first)
                    async with self.client(
                            arena, identity=identity,
                    ) as second:
                        # The former connection is not known to be dead
                        joined = await second.request(
                            'room.join', room=code,
                        )
                        self.assertEqual(joined['sid'], sid)
                        self.assertEqual(await gone(first), 4409)
                        snapshot = joined['sessions'][1]['snapshot']
                        self.assertFalse(snapshot['cube.link']['connected'])
                        self.assertIsNone(snapshot['session.info']['source'])
                        await plug(second)
                        # Answered after all that was told before
                        await host.request('room.join', room=code)
                        heard(host)

                await host.wait_for('cube.link', reason='lost')
                self.assertIsNone(arena.sessions[sid].pilot)
                state = await host.wait_for('room.state')
                while state['players'][1]['away'] is None:
                    state = await host.wait_for('room.state')
                self.assertAlmostEqual(
                    state['players'][1]['away'], time.time() + 120, delta=5,
                )

                async with self.client(arena, identity=identity) as third:
                    joined = await third.request('room.join', room=code)
                    self.assertEqual(joined['sid'], sid)
                    self.assertIsNone(
                        joined['snapshot']['room.state']['players'][1][
                            'away'
                        ],
                    )

        self.serve(scenario)


class TestArenaBattle(ArenaTestCase):
    """A battle, from the invitation to the ranking."""

    def test_bots(self) -> None:
        """Two bots play the battle through, the faster one winning."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host:
                opened = await host.request(
                    'room.open', role='spectator',
                    rules={**RULES, 'matches': 2},
                )
                invitation = Invitation.read(opened['invitation'])
                bots = [
                    Bot(invitation, name=name, time=seconds)
                    for name, seconds in (('slow', 0.5), ('fast', 0.3))
                ]
                playing = [asyncio.create_task(bot.play()) for bot in bots]

                ends = [
                    await host.wait_for('match.end') for _ in range(2)
                ]
                result = await host.wait_for('room.result')
                slow, fast = (bot.player for bot in bots)
                self.assertEqual(result['reason'], 'completed')
                self.assertEqual(
                    [line['name'] for line in result['standings']],
                    ['fast', 'slow'],
                )
                self.assertEqual(result['standings'][0]['wins'], 2)
                for end in ends:
                    self.assertEqual(end['ranking'], [fast, slow])
                    for solve in end['solves']:
                        self.assertEqual(
                            solve['moves'][0]['history'], False,
                        )
                        self.assertIsNotNone(
                            solve['moves'][0]['cube_timestamp'],
                        )
                self.assertNotEqual(
                    ends[0]['solves'][0]['facelets'],
                    ends[1]['solves'][0]['facelets'],
                )
                for line, seconds in zip(
                        result['standings'], (0.3, 0.5), strict=True,
                ):
                    for elapsed in line['times']:
                        self.assertAlmostEqual(
                            elapsed / MS, seconds * 1000, delta=150,
                        )

                # Ready again by themselves: a return match
                await host.wait_for('match.start', match='m3')
                arena.ask_to_stop()
                self.assertEqual(await asyncio.gather(*playing), [4410] * 2)
                self.assertEqual(await gone(host), 4410)

        self.serve(scenario)

    def test_human(self) -> None:
        """A human plays a bot, whose moves come at the end only."""
        async def scenario(arena: Arena) -> None:
            async with (
                self.host(arena) as host, self.client(arena, 'Eve') as eve,
            ):
                opened = await host.request('room.open', rules=RULES)
                sid = opened['sid']
                await eve.request(
                    'room.join', room=opened['room'], role='spectator',
                )
                bot = Bot(
                    Invitation.read(opened['invitation']),
                    name='bot', time=0.4,
                )
                playing = asyncio.create_task(bot.play())
                await plug(host)
                await host.request('room.ready', ready=True)

                scramble = await host.wait_for('session.scramble')
                target = scramble['facelets']
                await turn(host, SOLVED_FACELETS_3x3x3, target)
                at = (await host.wait_for('session.countdown'))['at']
                self.assertGreater(at, host.clock())
                await asyncio.sleep((at - host.clock()) / (1000 * MS))
                await turn(host, target, SOLVED_FACELETS_3x3x3)

                end = await host.wait_for('match.end')
                solves = {
                    solve['player']: solve for solve in end['solves']
                }
                self.assertEqual(
                    end['ranking'],
                    [host.identity.public.player, bot.player],
                )
                self.assertEqual(
                    solves[host.identity.public.player]['at'], at,
                )
                await host.wait_for('room.result')
                await host.request('room.leave')

                told = heard(eve)
                topics = {topic for _, topic in told}
                self.assertEqual(
                    {topic for topic in topics if topic.startswith('cube.')},
                    {'cube.link'} & topics,
                )
                self.assertNotIn('session.countdown', topics)
                self.assertIn((sid, 'session.result'), told)
                self.assertIn((bot.sid, 'session.step'), told)
                self.assertNotIn('session.stats', topics)

                arena.ask_to_stop()
                await playing

        self.serve(scenario)

    def test_stopped_by_a_key(self) -> None:
        """A solve given up is a DNF, told in the answer."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host:
                opened = await host.request('room.open', rules=RULES)
                bot = Bot(
                    Invitation.read(opened['invitation']),
                    name='bot', time=5,
                )
                playing = asyncio.create_task(bot.play())
                await plug(host)
                await host.request('room.ready', ready=True)
                target = (await host.wait_for('session.scramble'))['facelets']
                await turn(host, SOLVED_FACELETS_3x3x3, target)
                at = (await host.wait_for('session.countdown'))['at']
                await host.wait_for('match.state', phase='solving')
                await host.send(
                    'cube.move', move='U', clock=at + 90 * MS, serial=1,
                )
                # A time told by a client is not even read
                self.assertEqual(
                    await host.request('attempt.stop', clock=at, time=1),
                    {'time': 90 * MS, 'flag': 'DNF'},
                )
                await host.wait_for('match.result', cause='stopped')
                arena.ask_to_stop()
                await playing

        self.serve(scenario)

    def test_silence(self) -> None:
        """The limits come by themselves, nobody saying a word."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host:
                opened = await host.request(
                    'room.open', rules={**RULES, 'solve_within': 0.5},
                )
                bot = Bot(
                    Invitation.read(opened['invitation']),
                    name='bot', time=1000,
                )
                playing = asyncio.create_task(bot.play())
                await plug(host)
                await host.request('room.ready', ready=True)
                target = (await host.wait_for('session.scramble'))['facelets']
                await turn(host, SOLVED_FACELETS_3x3x3, target)
                async with asyncio.timeout(3):
                    end = await host.wait_for('match.end')
                    await host.wait_for('room.result')
                self.assertEqual(end['ranking'], [])
                arena.ask_to_stop()
                await playing

        self.serve(scenario)

    def test_bad_inputs(self) -> None:
        """A move that means nothing is refused, and changes nothing."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host:
                await host.request('room.open')
                await plug(host)
                for move in (
                        {'move': 'R', 'clock': -1},
                        {'move': 'R', 'clock': 2 ** 70},
                        {'move': 'x', 'clock': 1},
                        {'move': 'R', 'clock': 1, 'cube_timestamp': 'x'},
                ):
                    await host.send('cube.move', **move)
                await host.send(
                    'cube.move', move='R', clock=1, serial=1,
                    cube_timestamp=12.6,
                )
                await host.send('cube.rotation', move='y', clock=2)
                await host.send(
                    'cube.hold', up='U', front='F', sure=True, clock=3,
                )
                await host.request('room.ready')
                self.assertEqual(
                    [frame['error']['code'] for frame in host.refusals],
                    ['bad_request'] * 4,
                )

        self.serve(scenario)

    def test_link_cleaned(self) -> None:
        """What a client says of its cube cannot harm the others."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host, self.client(arena) as ann:
                code = (await host.request('room.open'))['room']
                await ann.request('room.join', room=code)
                await plug(host)
                info = await ann.wait_for('session.info')
                self.assertEqual(info['source']['device'], 'GAN[0m')
                await host.send(
                    'cube.link', connected=True, reason='opened\x1b',
                    mac_address='AB',
                )
                self.assertEqual(
                    await ann.wait_for('cube.link'),
                    {'connected': True, 'reason': 'opened'},
                )
                await host.send('cube.hardware', mac_address='AB')
                await host.request('room.ready')
                async with self.client(arena, 'Joe') as joe:
                    joined = await joe.request('room.join', room=code)
                snapshot = joined['sessions'][0]['snapshot']
                self.assertEqual(
                    {topic for topic in snapshot if topic[:5] == 'cube.'},
                    {'cube.link'},
                )
                await host.send('cube.link', connected=False)
                self.assertEqual(
                    await ann.wait_for('cube.link'),
                    {'connected': False, 'reason': 'lost'},
                )

        self.serve(scenario)

    def test_judged(self) -> None:
        """A bot said to be a human is suspected, and the host decides."""
        async def scenario(arena: Arena) -> None:
            async with (
                self.host(arena) as host, self.client(arena, 'Eve') as eve,
            ):
                opened = await host.request(
                    'room.open', role='spectator', rules=RULES,
                )
                await eve.request(
                    'room.join', room=opened['room'], role='spectator',
                )
                invitation = Invitation.read(opened['invitation'])
                bots = [
                    Bot(invitation, name=name, time=seconds)
                    for name, seconds in (('cheater', 0.5), ('bot', 0.6))
                ]
                cheater, bot = bots
                cheater.client = ArenaClient(
                    'test', invitation, Identity.generate(), player='Mallory',
                )
                playing = [asyncio.create_task(one.play()) for one in bots]

                result = await host.wait_for(
                    'match.result', player=cheater.player,
                )
                self.assertEqual(result['verdict'], 'suspect')
                self.assertEqual(result['reasons'], [
                    'regular_cadence', 'tps_out_of_range', 'solver_like',
                ])
                self.assertIsNone(result['ruling'])
                await host.wait_for('room.result')

                asked = {'match': 'm1', 'player': cheater.player}
                for client, args, code in (
                        (eve, {**asked, 'ruling': 'refuse'}, 'not_host'),
                        (host, {**asked, 'ruling': 'ban'}, 'bad_request'),
                        (host, asked, 'bad_request'),
                        (host, {**asked, 'match': 'm9', 'ruling': 'accept'},
                         'not_found'),
                        (host, {**asked, 'player': bot.player,
                                'ruling': 'refuse'}, 'not_allowed'),
                ):
                    with self.subTest(code, args=args):
                        self.assertEqual(
                            await self.refusal(
                                client.request('room.judge', **args),
                            ), code,
                        )

                await host.request('room.judge', **asked, ruling='refuse')
                for client in (host, eve):
                    ruling = await client.wait_for('match.ruling')
                    self.assertEqual(ruling['ruling'], 'refuse')
                    self.assertEqual(ruling['ranking'], [bot.player])

                arena.ask_to_stop()
                await asyncio.gather(*playing)

        self.serve(scenario)


class TestArenaNetwork(ArenaTestCase):
    """A battle over a network that is not a good one."""

    @staticmethod
    async def start(
            host: ArenaClient, guest: ArenaClient,
            **rules: float,
    ) -> str:
        """
        Bring two humans up to their scramble.

        Returns:
            The state to reach.

        """
        code = (await host.request(
            'room.open', rules={**RULES, **rules},
        ))['room']
        await guest.request('room.join', room=code)
        for player in (host, guest):
            await plug(player)
            await player.request('room.ready')
        for player in (host, guest):
            scramble = await player.wait_for('session.scramble')

        return str(scramble['facelets'])

    def test_results(self) -> None:
        """Whoever comes back is told the results they missed."""
        async def scenario(arena: Arena) -> None:
            identity = Identity.generate()
            async with self.host(arena) as host:
                guest = self.client(arena, identity=identity)
                await guest.open()
                target = await self.start(host, guest)
                for player in (host, guest):
                    await turn(player, SOLVED_FACELETS_3x3x3, target)
                at = (await host.wait_for('session.countdown'))['at']
                await asyncio.sleep((at - host.clock()) / (1000 * MS))
                await turn(host, target, SOLVED_FACELETS_3x3x3)
                steps = [await host.wait_for('session.step')]
                told = [await host.wait_for('match.result')]
                await guest.close()
                told.append(await host.wait_for('match.result'))
                self.assertEqual(
                    [result['cause'] for result in told], ['solved', 'lost'],
                )

                async with self.client(arena, identity=identity) as back:
                    joined = await back.request(
                        'room.join', room=arena.room and arena.room.code,
                    )
                    self.assertEqual(joined['results'], told)
                    first, *_ = joined['steps']
                    self.assertIn(
                        first.pop('sid'),
                        {told['sid'] for told in joined['sessions']},
                    )
                    self.assertEqual([first], steps)

        self.serve(scenario)

    def test_slow_network(self) -> None:
        """The GO is the same instant, and a hiccup costs nothing."""
        async def scenario(arena: Arena) -> None:
            way = Way(0.01, 0.03)
            with Relay(arena.port, way, way) as relay:
                async with self.host(arena) as host:
                    guest = self.client(arena)
                    guest.invitation = guest.invitation._replace(
                        port=relay.port,
                    )
                    async with guest:
                        target = await self.start(
                            host, guest, countdown=1,
                        )
                        for player in (host, guest):
                            await turn(player, SOLVED_FACELETS_3x3x3, target)
                        dates = [
                            (await player.wait_for('session.countdown'))['at']
                            for player in (host, guest)
                        ]
                        # One machine, one clock: the dates should be one
                        self.assertAlmostEqual(
                            dates[0] / MS, dates[1] / MS, delta=16,
                        )

                        await asyncio.sleep(
                            (dates[1] - guest.clock()) / (1000 * MS),
                        )
                        relay.silence()
                        await turn(guest, target, SOLVED_FACELETS_3x3x3)
                        await asyncio.sleep(0.5)
                        relay.restore()
                        result = await host.wait_for(
                            'match.result',
                            player=guest.identity.public.player,
                        )
                        self.assertEqual(result['cause'], 'solved')
                        # The hand is the one of a solver, not the dates
                        self.assertTrue({*result['reasons']}.isdisjoint({
                            'late_batch', 'arrival_drift', 'clock_backwards',
                        }))
                        self.assertLess(result['time'], 200 * MS)

        self.serve(scenario)

    def test_silent_arena(self) -> None:
        """A client sees by itself that nobody is there any more."""
        async def scenario(arena: Arena) -> None:
            with (
                Relay(arena.port) as relay,
                patch('term_timer.client.arena.PING_DELAY', 0.1),
                patch('term_timer.client.arena.CLOSE_DELAY', 0.1),
                patch('term_timer.client.arena.WELCOME_DELAY', 0.3),
            ):
                client = self.client(arena)
                client.invitation = client.invitation._replace(
                    port=relay.port,
                )
                async with client:
                    relay.silence()
                    self.assertNotIn(await gone(client), {4403, 4409, 4410})

                # No answer is not the end of an arena
                with self.assertRaises(ArenaUnreachableError) as caught:
                    await client.open()
                self.assertNotIsInstance(caught.exception, ArenaEndedError)

        self.serve(scenario)


class TestArenaEnd(ArenaTestCase):
    """An arena never stays for nobody."""

    def test_never_opened(self) -> None:
        """An arena whose room is not opened stops."""
        async def scenario(arena: Arena) -> None:
            await arena.stopping.wait()

        self.serve(scenario, opening_delay=0.05)

    def test_empty(self) -> None:
        """The last human gone, the room closes, bots or not."""
        async def scenario(arena: Arena) -> None:
            async with self.client(arena, 'bot', kind=Kind.BOT) as bot:
                async with self.host(arena) as host:
                    code = (await host.request('room.open'))['room']
                    await bot.request('room.join', room=code)
                    await host.request('room.leave')
                await bot.wait_for('room.state', phase='closed')
                self.assertEqual(await gone(bot), 4410)
                with self.assertRaises(ArenaGoneError):
                    await bot.request('room.leave')

        with patch(
                'term_timer.engine.room.EMPTY_DELAY', 100 * MS,
        ):
            self.serve(scenario)

    def test_bug(self) -> None:
        """A bug is told to who met it, and stops nothing."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host:
                await host.request('room.open')
                with (
                    patch.object(
                        type(arena.room), 'set_ready', side_effect=KeyError,
                    ),
                    self.assertLogs('term_timer.arena.server', 'ERROR'),
                ):
                    self.assertEqual(
                        await self.refusal(host.request('room.ready')),
                        'internal',
                    )
                await plug(host)
                await host.request('room.ready')

        self.serve(scenario)

    def test_no_room(self) -> None:
        """Before its room opens, an arena has nothing to conduct."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena):
                with self.assertRaisesRegex(ProtocolError, 'No room is open'):
                    arena.conduct(lambda _room, _now: [])
                with self.assertRaisesRegex(ProtocolError, 'No room is open'):
                    arena.standing(Mock())

        self.serve(scenario)

    def test_port_refused(self) -> None:
        """A port that cannot be had for another reason is told."""
        arena = Arena(ArenaOptions(host=LOCALHOST, address=LOCALHOST, port=0))
        with (
                patch.object(
                    arena, 'listen', side_effect=PermissionError(13, 'No'),
                ),
                self.assertRaises(PermissionError),
        ):
            asyncio.run(arena.start())

    def test_nobody_to_whisper_to(self) -> None:
        """What is for a player alone is dropped once they are gone."""
        async def scenario(arena: Arena) -> None:
            async with self.host(arena) as host:
                await host.request('room.open')
                with patch.object(arena, 'envelop') as envelop:
                    for pilot in (None, Mock(cid='gone')):
                        arena.whisper(Mock(pilot=pilot), 'cube.move', {})
                envelop.assert_not_called()

        self.serve(scenario)
