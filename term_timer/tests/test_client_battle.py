"""
Tests for the client of a battle.

What its processes do together is in ``test_battle_process.py``.
"""
import asyncio
import json
import operator
import unittest
from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from typing import Final
from unittest.mock import ANY
from unittest.mock import AsyncMock
from unittest.mock import Mock
from unittest.mock import patch

from term_timer.arguments import get_arguments
from term_timer.client.arena import ArenaEndedError
from term_timer.client.arena import ArenaUnreachableError
from term_timer.client.arena_launcher import ArenaDoor
from term_timer.client.arena_launcher import ArenaLauncher
from term_timer.client.battle import BattleClient
from term_timer.client.board import BattleBoard
from term_timer.client.connection import GoneError
from term_timer.client.keyboard import Key
from term_timer.client.launcher import LaunchError
from term_timer.client.request import complete_options
from term_timer.constants import SECOND
from term_timer.interface.screens.battle import Doubt
from term_timer.interface.screens.battle import Verdict
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.identity import Identity
from term_timer.protocol.invitation import Invitation

ME: Final = 'a' * 16
BOB: Final = 'b' * 16
BOT: Final = 'c' * 16

INVITATION: Final = Invitation('192.168.1.20', 5344, 'K7QM', 'f' * 32)


def line(player: str, name: str, **changes: Any) -> dict[str, Any]:  # ruff: ignore[any-type]
    """
    Spell a player as a room tells them.

    Returns:
        What it says of them.

    """
    return {
        'player': player, 'name': name, 'kind': 'human', 'role': 'player',
        'sid': name.lower(), 'ready': False, 'away': None, **changes,
    }


def room(*players: dict[str, Any], phase: str = 'waiting') -> dict[str, Any]:
    """
    Spell a room.

    Returns:
        What `room.state` says.

    """
    return {
        'room': 'K7QM', 'host': ME, 'phase': phase,
        'rules': {
            'matches': 5, 'countdown': 15, 'start_within': 60,
            'finish_within': 60,
        },
        'players': [
            line(ME, 'Ann'), line(BOB, 'Bob'),
            line(BOT, 'Bot 30', kind='bot', ready=True), *players,
        ],
    }


def result(
        player: str, seconds: float, cause: str = 'solved',
        **changes: Any,  # ruff: ignore[any-type]
) -> dict[str, Any]:
    """
    Spell the result of a match.

    Returns:
        What `match.result` says.

    """
    return {
        'match': 'm2',
        'player': player, 'time': int(seconds * SECOND), 'cause': cause,
        'flag': '' if cause == 'solved' else 'DNF',
        'verdict': 'verified', 'reasons': [], 'ruling': None, **changes,
    }


class BoardTestCase(unittest.TestCase):
    """A board in the middle of a match."""

    def setUp(self) -> None:
        """Start a match."""
        self.board = BattleBoard(ME)
        self.board.take('room.state', '', room(phase='running'))
        self.board.take(
            'match.start', '', {'match': 'm2', 'number': 2, 'total': 5},
        )


class TestBoard(BoardTestCase):
    """What is known of a battle."""

    def test_nothing_known(self) -> None:
        """A board nothing was told to answers."""
        board = BattleBoard(ME)
        self.assertTrue(board.is_waiting)
        self.assertFalse(board.is_host)
        self.assertEqual(
            (board.count, board.phase, board.humans, board.others),
            ('', '', [], []),
        )
        self.assertIsNone(board.left(0))

    def test_lobby(self) -> None:
        """A player is ready, away, or has no cube yet."""
        self.board.take('session.info', 'ann', {'source': {'device': 'GAN'}})
        self.board.take('room.state', '', room(
            line('d' * 16, 'Dan', away=12.0),
            line('e' * 16, 'Eve', role='spectator'),
        ))
        lobby = self.board.lobby('Ready ?')
        self.assertEqual(
            [
                (seat.who.name, seat.cube, seat.condition.text)
                for seat in lobby.seats
            ],
            [
                ('Ann', 'GAN', 'not ready'), ('Bob', '', 'no cube'),
                ('Bot 30', '', 'ready'), ('Dan', '', 'away'),
            ],
        )
        self.assertEqual(lobby.seats[0].who.roles, ('you', 'host'))
        self.assertEqual(self.board.count, '')

    def test_scramblers(self) -> None:
        """The others scramble, are done, or are out."""
        self.board.take('session.state', 'bob', {'state': 'scrambling'})
        self.board.take('session.state', 'bot 30', {'state': 'scrambled'})
        self.board.take('session.progress', 'bob', {'done': 3, 'total': 20})
        bob, bot = self.board.scramblers()
        self.assertEqual((bob.done, bob.total), (3, 20))
        self.assertEqual(bot.condition and bot.condition.text, 'scrambled')

        self.board.take('match.result', '', result(BOB, 0, 'not_scrambled'))
        bob, _ = self.board.scramblers()
        self.assertEqual(
            bob.condition and bob.condition.text, 'not scrambled in time',
        )

    def test_gap(self) -> None:
        """A gap compares the last step both did."""
        for sid, name, seconds in (
                ('bob', 'Cross', 3), ('ann', 'Cross', 4),
                ('ann', 'F2L 1', 6), ('bot 30', 'Block', 2),
        ):
            self.board.take(
                'session.step', sid, {'name': name, 'time': seconds * SECOND},
            )
        bob, bot = self.board.solvers()
        self.assertEqual((bob.step, bob.gap), ('Cross', SECOND))
        self.assertIsNone(bot.gap)

    def test_new_match(self) -> None:
        """Nothing of a match is left to the next one."""
        self.board.take(
            'session.step', 'bob', {'name': 'Cross', 'time': SECOND},
        )
        self.board.take('match.result', '', result(BOB, 20))
        self.board.take(
            'match.start', '', {'match': 'm3', 'number': 3, 'total': 5},
        )
        self.assertEqual((self.board.results, self.board.steps), ({}, {}))
        self.assertEqual(self.board.count, '3/5')

    def test_read_again(self) -> None:
        """Coming back forgets all but the names, and learns the results."""
        self.board.take(
            'session.step', 'bob', {'name': 'Cross', 'time': SECOND},
        )
        self.board.take('session.state', 'gone', {'state': 'solving'})
        self.board.take('match.result', '', result(ME, 12))
        fewer = room(phase='running')
        del fewer['players'][2]
        self.board.read(
            {
                'room.state': fewer,
                'match.start': {'match': 'm2', 'number': 2, 'total': 5},
                'match.state': {'phase': 'solving', 'until': 9.0},
            }, [], [result(BOB, 20)],
        )
        self.assertEqual((self.board.states, self.board.steps), ({}, {}))
        self.assertEqual([*self.board.results], [BOB])
        self.assertEqual(self.board.phase, 'solving')
        self.assertEqual(self.board.name(BOT), 'Bot 30')
        bob, = self.board.solvers()
        self.assertEqual(bob.time, 20 * SECOND)

    def test_left(self) -> None:
        """Seconds are counted up, and never under zero."""
        self.board.take(
            'match.state', '',
            {'phase': 'solving', 'until': 100.0, 'waiting': [ME, BOB]},
        )
        self.assertEqual(
            [self.board.left(now) for now in (89.5, 100, 130)], [11, 0, 0],
        )
        self.assertEqual(self.board.holders, ['Bob'])

    def test_who_left(self) -> None:
        """A player gone keeps their name."""
        gone = room(phase='running')
        gone['players'] = gone['players'][:1]
        self.board.take('room.state', '', gone)
        self.assertEqual(self.board.name(BOB), 'Bob')
        self.assertEqual(self.board.name('nobody'), '?')


class TestVerdicts(BoardTestCase):
    """What came out of a match and of a battle."""

    def end(self, *results: dict[str, Any]) -> Any:  # ruff: ignore[any-type]
        """
        End the match.

        Returns:
            Its view.

        """
        for told in results:
            self.board.take('match.result', '', told)
        ranking = sorted(
            (told for told in results if told['cause'] == 'solved'
             and told['verdict'] == 'verified'),
            key=operator.itemgetter('time'),
        )

        return self.board.match_view({
            'ranking': [told['player'] for told in ranking], 'standings': [],
        })

    def test_match(self) -> None:
        """A match is won, lost, tied or not finished."""
        for own, other, expected in (
                (20.0, 21.5, Verdict('WIN', 'by 1.50', 'good')),
                (21.5, 20.0, Verdict('LOSS', 'by 1.50', 'bad')),
                (20.0, 20.0, Verdict('WIN', 'by 0.00', 'good')),
        ):
            with self.subTest(own=own, other=other):
                view = self.end(result(ME, own), result(BOB, other))
                self.assertEqual(view.verdict, expected)

    def test_dnf(self) -> None:
        """A DNF tells its reason, and is not ranked."""
        view = self.end(result(ME, 12, 'stopped'), result(BOB, 20))
        self.assertEqual(view.verdict.word, 'DNF')
        self.assertEqual(
            [
                (score.rank, score.time, score.condition.text)
                for score in view.scores
            ],
            [(1, 20 * SECOND, 'verified'), (0, 0, 'stopped by hand')],
        )

    def test_refused(self) -> None:
        """A time refused is shown, with its reasons."""
        view = self.end(
            result(ME, 12, verdict='refused', reasons=['serial_gap']),
            result(BOB, 20),
        )
        self.assertEqual(view.scores[1].time, 12 * SECOND)
        self.assertEqual(
            view.scores[1].condition.text, 'refused: a move is missing',
        )
        self.assertEqual(view.verdict.word, 'DNF')

    def test_suspect(self) -> None:
        """What is odd is said, then what the host made of it."""
        for ruling, kind, text in (
                (None, 'caution', 'suspect: too regular, newer reason'),
                ('accept', 'good', 'accepted by the host'),
                ('refuse', 'bad', 'refused by the host'),
        ):
            with self.subTest(ruling=ruling):
                condition = self.board.score_condition(result(
                    BOB, 12, verdict='suspect', ruling=ruling,
                    reasons=['regular_cadence', 'newer_reason'],
                ))
                self.assertEqual(condition, (kind, text))

    def test_ruling(self) -> None:
        """A ruling corrects what was told, the ends included."""
        self.board.take('match.result', '', result(BOB, 12, 'stopped'))
        self.board.take('match.result', '', result(ME, 20))
        told = {'match': 'm2', 'ranking': [ME], 'standings': []}
        self.board.take('match.end', '', told)
        doubt, = self.board.pending
        self.assertEqual(
            self.board.doubt_view(doubt),
            Doubt(
                'Match 2', 'Bob', 12 * SECOND, 'stopped by hand',
                ranked=False,
            ),
        )

        ruling = {
            'match': 'm2', 'player': BOB, 'ruling': 'accept',
            'ranking': [BOB, ME], 'standings': [],
        }
        self.board.take('match.ruling', '', ruling)
        self.assertEqual(self.board.pending, [])
        self.assertEqual(
            self.board.spell_ruling(ruling),
            'The host accepted the 12.00 of Bob in match 2.',
        )
        view = self.board.match_view(self.board.ends['match.end'])
        self.assertEqual(
            [(score.rank, score.time) for score in view.scores],
            [(1, 12 * SECOND), (2, 20 * SECOND)],
        )
        self.assertEqual(told['ranking'], [ME])

    def test_ruling_of_a_former_match(self) -> None:
        """It changes where the battle stands, not the match shown."""
        self.board.take('match.result', '', result(
            BOB, 12, verdict='suspect', reasons=['solver_like'],
        ))
        self.board.take(
            'match.start', '', {'match': 'm3', 'number': 3, 'total': 5},
        )
        self.board.take('match.result', '', result(BOB, 30, match='m3'))
        self.board.take(
            'match.end', '',
            {'match': 'm3', 'ranking': [BOB], 'standings': ['former']},
        )
        ruling = {
            'match': 'm2', 'player': BOB, 'ruling': 'refuse', 'ranking': [],
            'standings': ['new'],
        }
        self.board.take('match.ruling', '', ruling)
        self.assertEqual(self.board.ends['match.end'], {
            'match': 'm3', 'ranking': [BOB], 'standings': ['new'],
        })
        self.assertIsNone(self.board.results[BOB]['ruling'])
        self.assertIn('match 2', self.board.spell_ruling(ruling))

        # Nor is anything said of a battle that is over
        self.board.take(
            'match.start', '', {'match': 'm6', 'number': 1, 'total': 5},
        )
        self.board.take('match.ruling', '', ruling)
        self.assertEqual(self.board.spell_ruling(ruling), '')

    def test_not_part_of_it(self) -> None:
        """Who did not play neither wins nor loses."""
        self.assertEqual(self.end(result(BOB, 20)).verdict, Verdict())

    def test_battle(self) -> None:
        """The average decides, the best time when nobody has one."""
        def standing(
                player: str, rank: int, average: int | None, *times: int,
        ) -> dict[str, Any]:
            return {
                'player': player, 'rank': rank, 'wins': 0,
                'average': average and average * SECOND,
                'best': min((time for time in times if time), default=0),
                'times': list(times),
            }

        for standings, expected, trimmed in (
                (
                    [
                        standing(ME, 1, 20, 20, 20, 20),
                        standing(BOB, 2, 22, 22, 22, 22),
                    ],
                    Verdict('WIN', 'by 2.00 on average', 'good'), True,
                ),
                (
                    [
                        standing(ME, 1, None, 20, 0),
                        standing(BOB, 2, None, 0, 22),
                    ],
                    Verdict('WIN', '', 'good'), False,
                ),
                (
                    [standing(ME, 1, None, 0), standing(BOB, 1, None, 0)],
                    Verdict('DNF', '', 'bad'), False,
                ),
        ):
            with self.subTest(expected=expected):
                view = self.board.battle_view(
                    {'standings': standings, 'reason': 'completed'},
                )
                self.assertEqual(view.verdict, expected)
                self.assertEqual(view.trimmed, trimmed)


class TestLauncher(unittest.IsolatedAsyncioTestCase):
    """The arena of a host."""

    def setUp(self) -> None:
        """Write the log elsewhere."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.launcher = ArenaLauncher()
        self.launcher.log = Path(directory.name) / 'logs' / 'arena.log'

    async def launch(self, program: str) -> ArenaDoor:
        """
        Start a program in the place of the arena.

        Returns:
            Where it says it is.

        """
        spawn = self.launcher.spawn
        with patch.object(
                self.launcher, 'spawn',
                lambda *_, output: spawn(
                    'timeit', '-n1', '-r1', program, output=output,
                ),
        ):
            return await self.launcher.start()

    async def test_door(self) -> None:
        """An arena says where it is, and is stopped."""
        door = ArenaDoor(5344, 'ab', 'cd')
        said = json.dumps(door._asdict())
        self.assertEqual(
            await self.launch(
                f'print({ said!r }, flush=True); '
                'import time; time.sleep(60)',
            ), door,
        )
        await self.launcher.stop()
        process = self.launcher.process
        self.assertIsNotNone(process and process.poll())
        await self.launcher.stop()

    async def test_failures(self) -> None:
        """An arena which dies, talks nonsense or is mute is told."""
        for program, delay in (
                ('raise SystemExit(3)', 10),
                ('print("[1, 2]", flush=True)', 10),
                ('import time; time.sleep(60)', 0.3),
        ):
            with (
                    self.subTest(program),
                    patch(
                        'term_timer.client.arena_launcher.START_DELAY', delay,
                    ),
                    self.assertRaisesRegex(LaunchError, r'arena\.log'),
            ):
                await self.launch(program)
            if self.launcher.process:
                self.launcher.process.wait(5)

    def test_bots(self) -> None:
        """Bots go through this machine, twins having two names."""
        with patch.object(self.launcher, 'spawn') as spawn:
            self.launcher.invite(INVITATION, [30.0, 8.5, 30.0])
        calls = [call.args for call in spawn.call_args_list]
        self.assertEqual(
            [call[-1] for call in calls], ['Bot 30', 'Bot 8.5', 'Bot 30 #2'],
        )
        for call in calls:
            self.assertIn('//127.0.0.1:5344/K7QM', call[1])


def make_options(*arguments: str) -> Namespace:
    """
    Read the command line of a guest.

    Returns:
        Its options.

    """
    with patch('sys.argv', [
            'term-timer', 'battle', 'join', INVITATION.link, *arguments,
    ]):
        options = get_arguments()

    return complete_options(options, options.method)


class ClientTestCase(unittest.IsolatedAsyncioTestCase):
    """A guest in a room, without a terminal nor an arena."""

    def setUp(self) -> None:
        """Bring a guest to a room, their arena being false."""
        self.client = BattleClient(
            make_options('-b', 'auto'), Identity.generate(), INVITATION,
        )
        self.client.board = BattleBoard(ME)
        self.client.board.take('room.state', '', room())
        self.client.sid = 'ann'
        self.server = Mock(
            request=AsyncMock(return_value={}), send=AsyncMock(), ahead=0,
        )
        self.client.daemon = self.server
        for name in ('write_lines', 'show_board', 'show_others'):
            patcher = patch.object(self.client.screen, name)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def press(self, char: str) -> list[Any]:
        """
        Press a key.

        Returns:
            What was asked to the arena.

        """
        self.server.request.reset_mock()
        await self.client.on_key(Key(char, self.client.asked + 1))

        return [
            (call.args[0], call.kwargs)
            for call in self.server.request.call_args_list
        ]


class TestClient(ClientTestCase):
    """What the keys and the events do."""

    async def test_lobby_keys(self) -> None:
        """A key says ready, and a host removes who they chose."""
        self.assertEqual(await self.press(' '), [
            ('room.ready', {'ready': True}),
        ])
        self.assertEqual(await self.press('k'), [])
        self.assertEqual(
            [key.label for key in self.client.keys], ['Remove', 'Cancel'],
        )
        # The list does not move under the finger
        fewer = room()
        del fewer['players'][1]
        self.client.board.take('room.state', '', fewer)
        self.assertEqual(await self.press('2'), [
            ('room.remove', {'player': BOT}),
        ])

        for char in ('\x1b', '9', 'z'):
            await self.press('k')
            self.assertEqual(await self.press(char), [])
            self.assertEqual(self.client.choices, [])

        self.assertEqual(await self.press('q'), [])
        self.assertEqual(self.client.reason, 'left')

    async def test_solving_keys(self) -> None:
        """Nothing but the stop is taken while the time runs."""
        self.client.board.take('room.state', '', room(phase='running'))
        self.client.state = 'solving'
        self.client.accepts = {'attempt.stop': []}
        for char in (' ', 'q', 'k', 'n'):
            self.assertEqual(await self.press(char), [])
        self.assertEqual(self.client.reason, '')
        self.assertEqual((await self.press('x'))[0][0], 'attempt.stop')

    async def test_judging_keys(self) -> None:
        """A host judges the oldest result, one at a time."""
        self.client.board.take(
            'match.start', '', {'match': 'm2', 'number': 2, 'total': 5},
        )
        self.assertEqual((await self.press('a'))[0][0], 'room.ready')
        for player in (BOB, BOT):
            self.client.board.take(
                'match.result', '', result(player, 12, 'stopped'),
            )
        self.assertEqual(
            [key.label for key in self.client.keys[:2]], ['Accept', 'Refuse'],
        )
        asked = self.client.asked
        self.assertEqual(await self.press('a'), [('room.judge', {
            'match': 'm2', 'player': BOB, 'ruling': 'accept',
        })])
        # A second press meant for the first question answers no other
        self.assertGreater(self.client.asked, asked)

        self.client.board.take('match.ruling', '', {
            'match': 'm2', 'player': BOB, 'ruling': 'accept',
            'ranking': [], 'standings': [],
        })
        self.assertEqual(
            (await self.press('r'))[0][1]['player'], BOT,
        )

        # Neither a guest nor a host who plays is asked
        self.client.board.take('room.state', '', {
            **room(), 'host': BOB,
        })
        self.assertFalse(self.client.can_judge)
        self.client.board.take('room.state', '', room(phase='running'))
        for phase, asked in (('scrambling', False), ('over', True)):
            with self.subTest(phase):
                self.client.board.take(
                    'match.state', '',
                    {'phase': phase, 'until': 1, 'waiting': []},
                )
                self.assertIs(self.client.can_judge, asked)
                self.assertEqual('a' in {
                    key.key for key in self.client.keys
                }, asked)

    async def test_early_key(self) -> None:
        """A key pressed before the question is not an answer."""
        self.client.asked = 100
        await self.client.on_key(Key(' ', 50))
        self.server.request.assert_not_called()

    async def test_secrets_kept(self) -> None:
        """Neither the address of the cube nor its gyroscope leaves."""
        await self.client.sender('cube.gyro', quaternion=[1, 0, 0, 0])
        self.server.send.assert_not_called()
        await self.client.sender(
            'cube.hardware', mac_address='AA', serial='1', hardware_name='G',
        )
        self.server.send.assert_awaited_once_with(
            'cube.hardware', hardware_name='G',
        )

    async def test_go(self) -> None:
        """The GO is shown once, a countdown put off showing none."""
        with (
                patch.object(self.client.screen, 'start_stopwatch') as start,
                patch.object(self.client.screen, 'wipe', AsyncMock()),
                patch('term_timer.client.battle.SOUND_PLAYER'),
        ):
            self.client.state = 'inspecting'
            self.client.inspections = 3
            await self.client.on_go(2, 1000)
            start.assert_not_called()

            await self.client.on_go(3, 1000)
            self.client.state = 'solving'
            await self.client.go(1000)
            start.assert_called_once_with(1000)

    async def test_farewells(self) -> None:
        """The reason of a closed connection is told."""
        for code, sentence, exit_code in (
                (4403, 'The host removed you from K7QM.', 0),
                (4409, 'You joined K7QM from another terminal.', 0),
                (4410, 'The arena closed.', 0),
        ):
            with (
                    self.subTest(code),
                    patch.object(self.client.screen, 'say') as say,
                    patch.object(self.client.screen, 'wipe', AsyncMock()),
            ):
                self.client.reason = ''
                self.server.opened.close_code = code
                await self.client.on_gone()
                self.assertEqual(say.call_args.args[0], sentence)
                self.assertEqual(self.client.code, exit_code)
                self.assertIsNone(self.client.returning)

    async def test_last_seconds(self) -> None:
        """The time left is told once it presses."""
        self.client.board.take('room.state', '', room(phase='running'))
        with patch(
                'term_timer.client.battle.time', Mock(time=lambda: 100.0),
        ):
            for until, expected in (
                    (None, ''), (900.0, ''), (130.0, '30s left to solve'),
            ):
                self.client.board.stand = {'phase': 'solving', 'until': until}
                self.assertEqual(
                    self.client.spell_left(solving=True), expected,
                )


class TestReturn(ClientTestCase):
    """How a player comes back, and when they give up."""

    def setUp(self) -> None:
        """Be in the middle of a solve."""
        super().setUp()
        self.client.state = 'solving'
        self.client.running = 1000
        self.client.accepts = {'attempt.stop': []}
        self.client.invitation = INVITATION
        self.server.opened.close_code = 1006
        for target in ('say', 'write_lines'):
            patcher = patch.object(self.client.screen, target)
            setattr(self, target, patcher.start())
            self.addCleanup(patcher.stop)
        for target, value in (
                ('RETURN_PERIOD', 0.01), ('RETURN_DELAY', 0.1),
        ):
            shorter = patch(f'term_timer.client.battle.{ target }', value)
            shorter.start()
            self.addCleanup(shorter.stop)

    say: Mock
    write_lines: Mock

    @property
    def said(self) -> list[str]:
        """The sentences shown."""
        return [call.args[0] for call in self.say.call_args_list]

    def answer(self, *errors: Exception | None) -> AsyncMock:
        """
        Prepare what each try to connect meets.

        Returns:
            What stands for the connection.

        """
        opening = AsyncMock(side_effect=errors)
        patcher = patch.object(self.client, 'open_connection', opening)
        patcher.start()
        self.addCleanup(patcher.stop)

        return opening

    async def lose(self) -> None:
        """Lose the connection, and do what comes until it is settled."""
        await self.client.on_gone()
        self.assertEqual(await self.press(' '), [])
        self.assertEqual(await self.press('x'), [])
        while not self.client.reason and self.client.away is not None:
            async with asyncio.timeout(2):
                step = await self.client.inbox.get()
            await step()

    def join(self, sid: str = 'ann', **answer: Any) -> None:  # ruff: ignore[any-type]
        """Prepare what the arena says to who comes back."""
        self.server.request.return_value = {
            'sid': sid, 'snapshot': {'room.state': room()}, 'results': [],
            'sessions': [], **answer,
        }

    async def test_back(self) -> None:
        """It is tried until it works, nothing of the solve being left."""
        self.join()
        opening = self.answer(ArenaUnreachableError('no'), None)
        with patch.object(self.client, 'arrive', AsyncMock()) as arrive:
            await self.lose()
        self.assertEqual(opening.await_count, 2)
        self.server.request.assert_awaited_with(
            'room.join', room='K7QM',
            options={'method': 'cf4op', 'orientation': ANY},
        )
        arrive.assert_awaited_once()
        self.assertEqual(
            self.said, ['The connection is lost.', 'You are back in K7QM.'],
        )
        self.assertFalse(self.client.solving)
        self.assertEqual((self.client.state, self.client.reason), ('init', ''))

    async def test_new_seat(self) -> None:
        """Coming back too late to a room that waits is told."""
        self.join('other')
        self.answer(None)
        with patch.object(self.client, 'arrive', AsyncMock()):
            await self.lose()
        self.assertIn('new player', self.said[-1])
        self.assertEqual(self.client.sid, 'other')

    async def test_ends(self) -> None:
        """What never comes back ends the command."""
        for error, sentence in (
                (ArenaEndedError('refused'), 'The arena is gone.'),
                (
                    ArenaUnreachableError('no'),
                    'The arena does not answer any more.',
                ),
        ):
            with self.subTest(sentence):
                self.client.reason = ''
                self.answer(*[error] * 50)
                await self.lose()
                self.assertEqual(self.said[-1], sentence)
                self.assertEqual(self.client.code, 1)

    async def test_seat_given_up(self) -> None:
        """A battle gone on without a player does not take them back."""
        for state, sentence in (
                ('running', 'Your seat was given up'),
                ('closed', 'The arena is gone.'),
        ):
            with self.subTest(state):
                self.client.reason = ''
                self.answer(None)
                self.server.request.side_effect = ProtocolError(
                    'wrong_state', 'No', state,
                )
                await self.lose()
                self.assertIn(sentence, self.said[-1])
                self.assertEqual(self.client.code, 1)

    async def test_gone_again(self) -> None:
        """A connection lost while coming back is looked for again."""
        self.join()
        self.server.request.side_effect = [
            GoneError('again'), self.server.request.return_value,
        ]
        opening = self.answer(None, None)
        with patch.object(self.client, 'arrive', AsyncMock()):
            await self.lose()
        self.assertEqual(opening.await_count, 2)
        self.assertEqual(self.said[-1], 'You are back in K7QM.')

    async def test_gone_while_arriving(self) -> None:
        """A connection lost with the cube on its way is one more loss."""
        self.join()
        opening = self.answer(None, None)
        self.client.cube.followed = Mock()
        with (
                patch.object(self.client, 'attach', AsyncMock(
                    side_effect=[GoneError('again'), None],
                )),
                patch.object(self.client, 'hear') as hear,
        ):
            await self.lose()
            self.assertIsNotNone(self.client.pulse)
        self.assertEqual(opening.await_count, 2)
        hear.assert_called_once()
        await self.client.take_leave()

    async def test_host(self) -> None:
        """A host goes through its own machine, and opens no other room."""
        self.client.hosting = Mock()
        self.join()
        opening = self.answer(None)
        with patch.object(self.client, 'arrive', AsyncMock()):
            await self.lose()
        target = opening.await_args_list[0].args[0]
        self.assertEqual(target.address, '127.0.0.1')
        self.server.request.assert_awaited_once_with(
            'room.join', room='K7QM', options=ANY,
        )

    async def test_ranking_missed(self) -> None:
        """The last ranking is shown once, whoever told it."""
        standing = {
            'player': ME, 'rank': 1, 'wins': 1, 'average': None,
            'best': 20 * SECOND, 'times': [20 * SECOND],
        }
        end = {
            'match': 'm1', 'ranking': [ME, BOB], 'standings': [standing],
        }
        entered = {
            'room.state': room(phase='running'),
            'match.start': {'match': 'm1', 'number': 1, 'total': 5},
            'match.state': {'phase': 'over', 'until': 9.0, 'waiting': []},
            'match.end': end,
        }
        results = [
            result(ME, 20, match='m1'), result(BOB, 21, match='m1'),
        ]
        for _ in range(2):
            self.client.snapshot = entered
            self.client.board.read(entered, [], results)
            await self.client.recover()
        self.write_lines.assert_called_once()

        # A battle ended meanwhile says it all
        self.client.snapshot = {
            'room.state': room(),
            'match.start': entered['match.start'], 'match.end': end,
            'room.result': {'standings': [standing], 'reason': 'completed'},
        }
        self.client.board.read(self.client.snapshot, [], results)
        await self.client.recover()
        self.assertEqual(self.write_lines.call_count, 2)
        self.assertTrue(self.client.board.is_waiting)

        # Of a battle one was not in, nothing
        self.client.summed = {}
        self.client.board.player = BOT
        await self.client.recover()
        self.assertEqual(self.write_lines.call_count, 2)


class TestUnbounded(unittest.IsolatedAsyncioTestCase):
    """What must end, whatever the arena does."""

    async def test_no_beat_left(self) -> None:
        """Leaving stops the pulse of the client."""
        client = BattleClient(
            make_options('-b', 'auto'), Identity.generate(), INVITATION,
        )
        client.daemon = Mock(request=AsyncMock())
        client.sid = 'ann'
        client.pulse = asyncio.create_task(client.beat())
        await client.take_leave()
        with self.assertRaises(asyncio.CancelledError):
            await client.pulse
        client.daemon.request.assert_awaited_once_with('room.leave')


if __name__ == '__main__':
    unittest.main()
