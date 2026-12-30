"""
Tests for the client of a battle.

What its processes do together is in ``test_battle_process.py``.
"""
import asyncio
import json
import operator
import time
import unittest
from argparse import Namespace
from http import HTTPStatus
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from typing import Final
from unittest.mock import ANY
from unittest.mock import AsyncMock
from unittest.mock import Mock
from unittest.mock import patch

from term_timer.arguments import get_arguments
from term_timer.arguments import get_parser
from term_timer.client.arena import ArenaEndedError
from term_timer.client.arena import ArenaUnreachableError
from term_timer.client.arena_launcher import BOT_NAMES
from term_timer.client.arena_launcher import ArenaDoor
from term_timer.client.arena_launcher import ArenaLauncher
from term_timer.client.battle import BattleClient
from term_timer.client.battle import BattleScreen
from term_timer.client.board import BOTS_DELAY
from term_timer.client.board import BattleBoard
from term_timer.client.connection import GoneError
from term_timer.client.footer import Footer
from term_timer.client.keyboard import Key
from term_timer.client.launcher import LaunchError
from term_timer.client.request import complete_options
from term_timer.client.watch import WatchClient
from term_timer.client.watch import WatchScreen
from term_timer.client.writing import WritingError
from term_timer.constants import MAX_BOTS
from term_timer.constants import SECOND
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import current_theme
from term_timer.interface.screens.battle import Doubt
from term_timer.interface.screens.battle import Mark
from term_timer.interface.screens.battle import Verdict
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.identity import Identity
from term_timer.protocol.invitation import USUAL_PORT
from term_timer.protocol.invitation import Invitation
from term_timer.scripts.commands import battle as battle_module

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
            'finish_within': 60, 'pause': 10,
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

    def test_bots_expected(self) -> None:
        """The bots of a host are waited for, but not for ever."""
        board = BattleBoard(ME)

        def tell(*names: str) -> None:
            state = room()
            state['players'] = [line(ME, 'Ann'), *(
                line(name, name, kind='bot') for name in names
            )]
            board.take('room.state', '', state)

        tell()
        late = BOTS_DELAY
        self.assertFalse(board.expects_bots(0))
        self.assertEqual(board.spell_bots(0), '')

        board.invite_bots(2, 0)
        self.assertTrue(board.expects_bots(late - 1))
        self.assertEqual(
            board.spell_bots(0), 'Waiting for the bots, 0 of 2 are here.',
        )
        self.assertFalse(board.expects_bots(late))
        self.assertEqual(
            board.spell_bots(late), '2 bots of 2 did not come.',
        )

        # One the host removed did come
        tell('x')
        tell('y')
        for date in (0, late):
            self.assertFalse(board.expects_bots(date))
            self.assertEqual(board.spell_bots(date), '')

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
                ('Eve', '', 'watching'),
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
            [{'sid': 'bob', 'name': 'OLL', 'time': SECOND}],
        )
        self.assertEqual(self.board.states, {})
        self.assertEqual(
            {
                sid: [step['name'] for step in steps]
                for sid, steps in self.board.steps.items()
            }, {'bob': ['OLL']},
        )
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


class TestOwnSolve(BoardTestCase):
    """The solve a player keeps of a match."""

    @staticmethod
    def end(*moves: tuple[str, int]) -> dict[str, Any]:
        """
        Spell the end of a match.

        Returns:
            What `match.end` says of the moves.

        """
        return {'match': 'm2', 'solves': [
            {'player': BOB, 'moves': [{'move': 'F', 'clock': 1}]},
            {'player': ME, 'at': 5, 'moves': [
                {'move': move, 'clock': clock * 1000 * 1000}
                for move, clock in moves
            ]},
        ]}

    def test_solve(self) -> None:
        """The time counts from the GO, the moves from the first one."""
        self.board.take('session.scramble', 'ann', {'scramble': "U' R'"})
        self.board.take('session.scramble', 'bob', {'scramble': 'F'})
        self.board.take('session.info', 'ann', {'source': {'device': 'GAN'}})
        moves = (('R', 700), ('x', 800), ('U', 950))
        self.assertIsNone(self.board.own_solve(self.end(*moves)))

        self.board.take('match.result', '', result(ME, 2))
        self.assertEqual(self.board.own_solve(self.end(*moves)), {
            'time': 2 * SECOND, 'scramble': "U' R'",
            'moves': 'R@0 x@100 U@250', 'device': 'GAN',
        })
        self.assertIsNone(self.board.own_solve(self.end()))
        self.assertIsNone(self.board.own_solve({'match': 'm2'}))

        self.board.take('match.result', '', result(ME, 0, 'lost'))
        self.assertIsNone(self.board.own_solve(self.end(*moves)))


class TestWatched(BoardTestCase):
    """A match, for who only watches."""

    def setUp(self) -> None:
        """Watch, everyone else playing."""
        super().setUp()
        self.board.player = 'z' * 16

    def step(self, sid: str, name: str, seconds: float) -> None:
        """Do a step."""
        self.board.take(
            'session.step', sid, {'name': name, 'time': int(seconds * SECOND)},
        )

    def gaps(self) -> list[float | None]:
        """
        Read what each player lost on the first one.

        Returns:
            The seconds.

        """
        return [
            None if player.gap is None else player.gap / SECOND
            for player in self.board.watch_view('').players
        ]

    def test_columns(self) -> None:
        """The pairs are a single part, a method unknown is still told."""
        self.board.take(
            'session.info', 'bob', {'source': None, 'options': {
                'method': 'lbl',
            }},
        )
        self.step('ann', 'Cross', 3)
        self.step('ann', 'F2L BR', 6)
        self.step('ann', 'F2L FL', 9)
        self.step('bot 30', 'New part', 2)
        view = self.board.watch_view('12s left')
        self.assertEqual(view.columns, (
            'Cross', 'F2L', 'OLL', 'PLL', 'FL', 'SL', 'LL', 'New part',
        ))
        ann, bob, _ = view.players
        self.assertEqual(ann.marks[:3], (
            Mark(3 * SECOND), Mark(9 * SECOND, 2), None,
        ))
        self.assertEqual({*bob.marks}, {None})
        self.assertEqual((view.title, view.left), ('Match 2/5', '12s left'))

    def test_gaps(self) -> None:
        """Everyone is compared to the one ahead, at what both did."""
        self.assertEqual(self.gaps(), [None, None, None])
        self.step('ann', 'Cross', 3)
        self.step('bob', 'Cross', 4)
        self.assertEqual(self.gaps(), [None, 1, None])
        # More steps are ahead of a faster first one
        self.step('bob', 'F2L FR', 6)
        self.assertEqual(self.gaps(), [-1, None, None])
        self.step('ann', 'F2L BL', 8)
        self.assertEqual(self.gaps(), [2, None, None])
        self.step('bot 30', 'FL', 1)
        self.assertEqual(self.gaps(), [2, None, None])

        # Done comes first, a DNF is compared to nobody
        self.board.take('match.result', '', result(BOT, 30))
        self.board.take('match.result', '', result(ME, 32))
        self.board.take('match.result', '', result(BOB, 0, 'lost'))
        self.assertEqual(self.gaps()[0], 2)
        ann, bob, bot = self.board.watch_view('').players
        self.assertEqual((ann.time, bot.gap), (32 * SECOND, None))
        self.assertEqual(
            [player.condition.text for player in (ann, bob, bot)],
            ['solved', 'link lost', 'solved'],
        )

    def test_go_date(self) -> None:
        """The start is found from the end, once a human is done too."""
        self.board.room['rules']['solve_within'] = 300
        self.assertIsNone(self.board.go_date())
        self.board.take(
            'match.state', '', {'phase': 'solving', 'until': 1300.0},
        )
        self.assertEqual(self.board.go_date(), 1000)
        # A bot presses nobody
        self.board.take('match.result', '', result(BOT, 10))
        self.assertEqual(self.board.go_date(), 1000)
        self.board.take('match.result', '', result(BOB, 20))
        self.board.take(
            'match.state', '', {'phase': 'solving', 'until': 1080.0},
        )
        self.assertEqual(self.board.go_date(), 1000)
        # The next one changes nothing to it
        self.board.take('match.result', '', result(ME, 25))
        self.assertEqual(self.board.go_date(), 1000)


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

        for standings, expected, trimmed, rule, winners in (
                (
                    [
                        standing(ME, 1, 20, 20, 20, 20),
                        standing(BOB, 2, 22, 22, 22, 22),
                    ],
                    Verdict('WIN', 'by 2.00 on average', 'good'), True,
                    'average of 3', ('Ann',),
                ),
                (
                    [
                        standing(ME, 1, None, 20, 0),
                        standing(BOB, 2, None, 0, 22),
                    ],
                    Verdict('WIN', '', 'good'), False,
                    'time', ('Ann',),
                ),
                (
                    [
                        standing(ME, 1, 20, *(20,) * 5),
                        standing(BOB, 1, 20, *(20,) * 5),
                    ],
                    Verdict('WIN', 'by 0.00 on Ao5', 'good'), True,
                    'Ao5', ('Ann', 'Bob'),
                ),
                (
                    [standing(ME, 1, None, 0), standing(BOB, 1, None, 0)],
                    Verdict('DNF', '', 'bad'), False, 'time', (),
                ),
        ):
            with self.subTest(expected=expected):
                view = self.board.battle_view(
                    {'standings': standings, 'reason': 'completed'},
                )
                self.assertEqual(view.verdict, expected)
                self.assertEqual(view.trimmed, trimmed)
                self.assertEqual((view.rule, view.winners), (rule, winners))

    def test_rule(self) -> None:
        """The room says what wins, as cubers call it."""
        for matches, expected in (
                (1, 'best time wins'), (3, 'best average of 3 wins'),
                (5, 'best Ao5 wins'), (12, 'best Ao12 wins'),
        ):
            with self.subTest(matches=matches):
                self.board.room['rules']['matches'] = matches
                rules = self.board.lobby('').rules
                self.assertIn(expected, rules)
                self.assertIn('pause 10s', rules)

    def test_doubt_on_a_dnf(self) -> None:
        """A doubt about a time not solved tells both why."""
        doubt = {
            **result(BOB, 0, verdict='suspect', reasons=['odd_thing']),
            'cause': 'dnf', 'number': 2,
        }
        view = self.board.doubt_view(doubt)
        self.assertTrue(view.reason.endswith(', odd thing'), view)
        self.assertFalse(view.ranked)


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
        """Bots go through this machine, named after their level."""
        with patch.object(self.launcher, 'spawn') as spawn:
            self.launcher.invite(INVITATION, [30.0, 8.5])
        calls = [call.args for call in spawn.call_args_list]
        for call, level, seconds in zip(
                calls, (3, 0), ('30', '8.5'), strict=True,
        ):
            self.assertIn('//127.0.0.1:5344/K7QM', call[1])
            name, spelled = call[-1].rsplit(' ', 1)
            self.assertIn(name, BOT_NAMES[level][1])
            self.assertEqual(spelled, seconds)

    def test_bot_times(self) -> None:
        """Some are ahead of the average, others behind, none being far."""
        self.assertEqual(self.launcher.draw_times(0, 30), [])
        with patch('term_timer.client.arena_launcher.ODDS', 0):
            self.assertEqual(self.launcher.draw_times(1, 30), [30])
            self.assertEqual(self.launcher.draw_times(1, 0.2), [1])
            for _ in range(200):
                times = self.launcher.draw_times(MAX_BOTS, 30)
                self.assertEqual(len(times), MAX_BOTS)
                self.assertEqual(times, sorted(times))
                self.assertTrue(24 <= times[0] < 30 < times[-1] <= 36)

    def test_odd_bots(self) -> None:
        """Those out of it are much stronger, or much weaker."""
        with patch('term_timer.client.arena_launcher.ODDS', 1):
            times = [
                seconds for _ in range(100)
                for seconds in self.launcher.draw_times(MAX_BOTS, 30)
            ]
        stronger = [seconds for seconds in times if seconds < 30]
        weaker = [seconds for seconds in times if seconds > 30]
        self.assertTrue(stronger and weaker)
        self.assertTrue(all(16 <= seconds <= 21 for seconds in stronger))
        self.assertTrue(all(42 <= seconds <= 51 for seconds in weaker))

    def test_bots_asked_for(self) -> None:
        """Drawn or given, never both, and never too many."""
        choose = self.launcher.choose_bots
        self.assertEqual(choose(0, None, []), [])
        self.assertEqual(choose(0, None, [30.0, 40.0]), [30.0, 40.0])
        for average, asked in ((None, 30), (25.0, 25.0)):
            with patch.object(self.launcher, 'draw_times') as draw:
                choose(MAX_BOTS, average, [])
            draw.assert_called_once_with(MAX_BOTS, asked)
        for count, average, times, words in (
                (30, None, [], 'their times go to --bot-times'),
                (-1, None, [], '--bots is how many'),
                (0, None, [30.0] * 8, '7 bots at most'),
                (0, 30.0, [], '--average needs --bots'),
                (2, None, [30.0], 'goes without'),
                (0, 25.0, [30.0], 'goes without'),
        ):
            with (
                    self.subTest(words=words),
                    self.assertRaisesRegex(BadRequestError, words),
            ):
                choose(count, average, times)

    def test_bot_names(self) -> None:
        """A full room of one level has no twins, and names fit."""
        for seconds, (_, names) in zip(
                (11.99, 12, 20, 30, 45, 60), BOT_NAMES, strict=True,
        ):
            with self.subTest(seconds=seconds):
                drawn = self.launcher.name_bots([seconds] * MAX_BOTS)
                self.assertEqual(len(set(drawn)), MAX_BOTS)
                self.assertLessEqual(
                    {name.rsplit(' ', 1)[0] for name in drawn}, set(names),
                )
                # What an arena keeps of a name
                self.assertLessEqual(max(map(len, drawn)), 24)

    async def test_no_output(self) -> None:
        """An arena nothing can be read from does not start."""
        process = Mock(stdout=None)
        with (
                patch.object(self.launcher, 'spawn', return_value=process),
                self.assertRaisesRegex(LaunchError, 'does not start'),
        ):
            await self.launcher.start()

    async def test_arena_recognised(self) -> None:
        """An arena is joined once its fingerprint is recognised."""
        where = ['127.0.0.1:5344', 'ABCDEF']
        located = Invitation('127.0.0.1', 5344, 'ABCDEF', '')
        for answer, expected in (
                ('y', located._replace(fingerprint='ab')), ('', None),
        ):
            with (
                    self.subTest(answer=answer),
                    patch.object(Invitation, 'locate', return_value=located),
                    patch.object(
                        battle_module, 'ask_fingerprint',
                        AsyncMock(return_value='ab'),
                    ),
                    patch.object(SCREEN, 'ask', return_value=answer),
            ):
                self.assertEqual(
                    await battle_module.find_room(where), expected,
                )
        with self.assertRaisesRegex(BadRequestError, 'code of a room'):
            await battle_module.find_room([*where, 'more'])

    async def test_arena_not_recognised(self) -> None:
        """Nothing is said to an arena the player does not know."""
        for arguments in (('join', 'x', '-b'), ('watch', 'x')):
            options = get_parser().parse_args(['battle', *arguments])
            with (
                    self.subTest(arguments),
                    patch.object(
                        battle_module, 'find_room',
                        AsyncMock(return_value=None),
                    ),
                    patch.object(battle_module, 'Identity'),
                    patch.object(battle_module, 'refuse') as refuse,
            ):
                await battle_module.battle(options)
                refuse.assert_called_once_with(
                    'Nothing was said to this arena.', 'none',
                )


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

    async def test_bots_expected(self) -> None:
        """Nobody is ready before the bots, unless they do not come."""
        self.client.board.invite_bots(2, time.perf_counter_ns())
        self.assertNotIn('Ready', [key.label for key in self.client.keys])
        self.assertIn('1 of 2 are here', self.client.advice)
        self.assertEqual(await self.press(' '), [])

        self.client.board.invite_bots(2, time.perf_counter_ns() - BOTS_DELAY)
        self.assertIn('Ready', [key.label for key in self.client.keys])
        self.assertEqual(
            self.client.advice,
            '1 bot of 2 did not come. Press any key when you are ready.',
        )
        self.assertEqual(await self.press(' '), [
            ('room.ready', {'ready': True}),
        ])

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


class TestAccidents(ClientTestCase):
    """What goes wrong in a room, and what is said of it."""

    def setUp(self) -> None:
        """Listen to what is said."""
        super().setUp()
        say = patch.object(self.client.screen, 'say')
        self.say = say.start()
        self.addCleanup(say.stop)
        wipe = patch.object(self.client.screen, 'wipe', AsyncMock())
        wipe.start()
        self.addCleanup(wipe.stop)

    @property
    def said(self) -> str:
        """The last sentence shown."""
        return str(self.say.call_args.args[0])

    async def test_no_room(self) -> None:
        """Neither hosting nor invited, there is nowhere to go."""
        self.client.invitation = None
        with self.assertRaisesRegex(LaunchError, 'No room to join'):
            await self.client.reach()
        # Nor to come back to
        await self.client.reopen()
        self.server.request.assert_not_called()

    async def test_other_version(self) -> None:
        """A guest knows that the arena is not theirs."""
        self.server.outdated = True
        with patch.object(self.client, 'open_connection', AsyncMock()):
            await self.client.reach()
        self.assertIn('another version', self.said)

    async def test_arena_gone_at_the_door(self) -> None:
        """An arena leaving as one comes in is told."""
        with (
                patch.object(
                    self.client, 'come_in',
                    AsyncMock(side_effect=GoneError('gone')),
                ),
                self.assertRaisesRegex(LaunchError, 'without a word'),
        ):
            await self.client.enter()

    async def test_usual_port_taken(self) -> None:
        """A host is told that a firewall may stop the others."""
        self.client.hosting = Mock(bots=[])
        for port, warned in ((USUAL_PORT, False), (USUAL_PORT + 1, True)):
            self.say.reset_mock()
            self.client.invitation = INVITATION._replace(port=port)
            self.assertTrue(self.client.announce())
            self.assertEqual(
                any('firewall' in call.args[0]
                    for call in self.say.call_args_list),
                warned,
            )

    async def test_gone_while_leaving(self) -> None:
        """Whoever leaves does not come back."""
        self.client.leaving = True
        await self.client.on_gone()
        self.assertEqual(self.client.reason, 'gone')
        await self.client.on_gone()
        self.assertIsNone(self.client.returning)
        self.say.assert_not_called()

    async def test_command_refused(self) -> None:
        """A refusal is told, an arena gone is not."""
        self.server.request.side_effect = GoneError('gone')
        await self.client.ask('room.ready', ready=True)
        self.say.assert_not_called()

        self.server.request.side_effect = ProtocolError(
            ErrorCode.WRONG_STATE, 'Too late',
        )
        await self.client.ask('room.ready', ready=True)
        self.assertEqual(self.said, 'Too late.')

    async def test_go_put_off(self) -> None:
        """Who is waited for is named, and why."""
        self.client.board.stand = {'waiting': [BOB]}
        self.assertEqual(
            self.client.held_message, 'The GO is put off, waiting for Bob.',
        )
        self.client.board.states['bob'] = 'scrambling'
        self.assertEqual(
            self.client.held_message,
            'Bob turned before the GO: it is put off.',
        )

    async def test_rulings(self) -> None:
        """The ranking comes back with a ruling, unless a match runs."""
        board = Mock(is_waiting=False, is_paused=False, ends={})
        board.spell_ruling.return_value = ''
        shown = Mock()
        with patch.multiple(
                self.client, board=board, show=Mock(),
                show_match=shown.match, show_battle=shown.battle,
        ):
            await self.client.on_ruling({})
            self.say.assert_not_called()

            board.spell_ruling.return_value = 'The host accepts it.'
            await self.client.on_ruling({})
            self.assertEqual(self.said, 'The host accepts it.')
            self.assertEqual(shown.mock_calls, [])

            board.is_paused = True
            await self.client.on_ruling({})
            self.assertEqual(shown.mock_calls, [])

            board.ends = {'match.end': {'match': 'm2'}}
            await self.client.on_ruling({})
            shown.match.assert_called_once_with({'match': 'm2'})

            board.ends['room.result'] = {'reason': 'completed'}
            await self.client.on_ruling({})
            shown.battle.assert_called_once_with({'reason': 'completed'})

    def test_low_window(self) -> None:
        """The others leave a window too low for everybody."""
        screen = self.client.screen
        self.assertIsInstance(screen, BattleScreen)
        with (
                patch.object(
                    BattleScreen.__base__, 'draw_attempt',
                    return_value=['time'],
                ),
                patch.object(screen, 'draw_under', return_value=['Bob']),
                patch.object(SCREEN, 'region') as region,
        ):
            for room_left, expected in ((2, ['time', 'Bob']), (1, ['time'])):
                region.room = room_left
                self.assertEqual(
                    screen.draw_attempt(current_theme(), 80), expected,
                )


class TestKeeping(ClientTestCase):
    """The solves given to the daemon."""

    def setUp(self) -> None:
        """Solve a match, the daemon being false."""
        super().setUp()
        self.converse = AsyncMock()
        self.client.keeper.writer = Mock(converse=self.converse)
        self.solve(1)
        patcher = patch.object(self.client.screen, 'say')
        self.say = patcher.start()
        self.addCleanup(patcher.stop)

    def solve(self, number: int) -> None:
        """Solve a match."""
        name = f'm{ number }'
        board = self.client.board
        board.take(
            'match.start', '', {'match': name, 'number': number, 'total': 5},
        )
        board.take('session.scramble', 'ann', {'scramble': "R'"})
        board.take('match.result', '', result(ME, number, match=name))
        self.ending = {
            'match': name, 'ranking': [ME], 'standings': [],
            'solves': [{'player': ME, 'moves': [{'move': 'R', 'clock': 9}]}],
        }

    async def test_once(self) -> None:
        """A match told twice, by a return, is given once."""
        for _ in range(2):
            self.client.keep(self.ending)
        await self.client.keep_last()
        self.converse.assert_awaited_once_with('solves.add', {
            'kind': 'match', 'solve': {
                'date': ANY, 'time': SECOND, 'scramble': "R'", 'moves': 'R@0',
                'device': '',
            },
        })
        self.say.assert_called_once_with(
            '1 solve saved in solves/battle.', 'good',
        )

    async def test_missed(self) -> None:
        """The end of a match missed is as good as heard."""
        self.client.snapshot = {'match.end': self.ending}
        await self.client.recover()
        await self.client.keep_last()
        self.converse.assert_awaited_once()

    async def test_free_play(self) -> None:
        """Nothing is written of a free play."""
        self.client.options.free_play = True
        self.client.keep(self.ending)
        await self.client.keep_last()
        self.converse.assert_not_called()
        self.say.assert_not_called()

    async def test_waiting(self) -> None:
        """A solve waits for the daemon, and is told once it is written."""
        self.converse.side_effect = WritingError('No daemon')
        self.client.keep(self.ending)
        await (await self.client.inbox.get())()
        self.assertIn('No daemon', self.say.call_args.args[0])

        self.converse.side_effect = None
        self.solve(2)
        self.client.keep(self.ending)
        await self.client.keep_last()
        self.assertEqual(
            [
                call.args[1]['solve']['time'] // SECOND
                for call in self.converse.await_args_list
            ], [1, 1, 2],
        )
        self.say.assert_called_with('2 solves saved in solves/battle.', 'good')

    async def test_refused(self) -> None:
        """One refused for good leaves the others through, and a trace."""
        self.converse.side_effect = [
            WritingError('Bad', HTTPStatus.BAD_REQUEST), None,
            WritingError('Bad', HTTPStatus.BAD_REQUEST),
        ]
        for solve in ({'time': 1}, {'time': 2}):
            self.client.keeper.add(solve)
        self.assertEqual(await self.client.keeper.flush(), 'Bad')
        with (
            patch('term_timer.client.battle.DEBUG', new=True),
            self.assertLogs('term_timer.client.keeper', 'ERROR') as logs,
        ):
            await self.client.keep_last()
        self.assertIn('{"time": 1}', logs.output[0])
        self.assertEqual(
            self.say.call_args.args[0], '1 solve may be lost, see the log: Bad',
        )

    async def test_no_log(self) -> None:
        """Without a log, none is promised, nor written on the screen."""
        self.converse.side_effect = WritingError('Bad')
        self.client.keeper.add({'time': 1})
        with (
            patch('term_timer.client.battle.DEBUG', new=False),
            self.assertNoLogs('term_timer.client.keeper'),
        ):
            await self.client.keep_last()
        self.assertEqual(
            self.say.call_args.args[0], '1 solve may be lost: Bad',
        )

    async def test_stuck(self) -> None:
        """A daemon that never answers holds nobody back."""
        async def never(*_: object) -> None:
            await asyncio.sleep(60)

        self.converse.side_effect = never
        self.client.keeper.add({'time': 1})
        with patch('term_timer.client.battle.KEEPING_DELAY', 0.01):
            async with asyncio.timeout(2):
                await self.client.keep_last()
        self.assertIn('does not answer', self.say.call_args.args[0])


class TestWatchClient(unittest.IsolatedAsyncioTestCase):
    """Who only watches."""

    def setUp(self) -> None:
        """Watch a room, its arena being false."""
        with patch('sys.argv', [
                'term-timer', 'battle', 'watch', INVITATION.link,
        ]):
            options = get_arguments()
        self.client = WatchClient(
            complete_options(options, options.method), INVITATION,
        )
        self.server = Mock(request=AsyncMock(return_value={
            'sid': None, 'snapshot': {'room.state': room()}, 'sessions': [],
        }), ahead=0)
        self.client.daemon = self.server
        for name in (
                'write_lines', 'show_board', 'show_others', 'say',
                'start_stopwatch',
        ):
            patcher = patch.object(self.client.screen, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    start_stopwatch: Mock
    write_lines: Mock

    async def press(self, char: str) -> None:
        """Press a key."""
        await self.client.on_key(Key(char, self.client.asked + 1))

    async def test_come_in(self) -> None:
        """A spectator says so, has no session, and leaves the room."""
        await self.client.come_in()
        self.server.request.assert_awaited_once_with(
            'room.join', room='K7QM', role='spectator',
        )
        self.assertEqual(self.client.sid, '')
        await self.client.take_leave()
        self.server.request.assert_awaited_with('room.leave')

    async def test_keys(self) -> None:
        """Nothing is taken but leaving, unless one is the host."""
        await self.client.come_in()
        self.server.request.reset_mock()
        for char in (' ', 'n', 'x', 'a', 'k'):
            await self.press(char)
        self.server.request.assert_not_called()
        self.assertEqual([key.label for key in self.client.keys], ['Leave'])

        self.client.board.take('room.state', '', {
            **room(), 'host': self.client.board.player,
        })
        await self.press('k')
        await self.press('1')
        self.server.request.assert_awaited_once_with('room.remove', player=ME)
        await self.press('q')
        self.assertEqual(self.client.reason, 'left')

    async def test_time(self) -> None:
        """The time starts once, where it would be for a player."""
        running = room(phase='running')
        running['rules']['solve_within'] = 300
        self.client.board.take('room.state', '', running)
        self.client.board.take(
            'match.start', '', {'match': 'm1', 'number': 1, 'total': 5},
        )
        state = {'phase': 'solving', 'until': time.time() + 290, 'waiting': []}
        before = time.perf_counter_ns()
        for _ in range(2):
            await self.client.on_event('match.state', '', state)
        self.start_stopwatch.assert_called_once()
        self.assertAlmostEqual(
            (before - self.start_stopwatch.call_args.args[0]) / SECOND, 10,
            delta=0.5,
        )
        self.assertIsNone(self.client.choose_board())

        # The next match has a time of its own
        await self.client.on_event(
            'match.start', '', {'match': 'm2', 'number': 2, 'total': 5},
        )
        await self.client.on_event('match.state', '', state)
        self.assertEqual(self.start_stopwatch.call_count, 2)

    async def test_drawings(self) -> None:
        """Each phase has something to look at, without a You."""
        self.client.board.take('room.state', '', room(phase='running'))
        self.client.board.take(
            'match.start', '', {'match': 'm1', 'number': 1, 'total': 5},
        )
        for phase, waiting, expected in (
                ('scrambling', [BOB], 'left to scramble'),
                ('inspecting', [], 'GO in '),
                ('over', [], 'Next match in'),
                ('over', [BOB], 'Bob holds the next match'),
        ):
            with self.subTest(phase, waiting=waiting):
                self.client.board.take('match.state', '', {
                    'phase': phase, 'until': time.time() + 5,
                    'waiting': waiting,
                })
                draw = self.client.choose_board()
                text = '\n'.join(
                    line.plain for line in (draw or (lambda *_: []))(
                        current_theme(), 80,
                    )
                )
                self.assertIn(expected, text)
                self.assertNotIn('You', text)

        # Nothing presses as long as no human is done
        self.client.board.take(
            'match.state', '', {'phase': 'scrambling', 'until': None},
        )
        draw = self.client.choose_board()
        self.assertIn('Match 1/5   scrambling', (
            draw(current_theme(), 80)[0].plain if draw else ''
        ))

    async def test_ranking_worth_showing(self) -> None:
        """Every ranking concerns who watches."""
        self.assertTrue(self.client.concerns({}))

    async def test_not_told_twice(self) -> None:
        """A room which is gone is not left again."""
        await self.client.come_in()
        self.server.request.reset_mock()
        self.client.reason = 'closed'
        await self.client.take_leave()
        self.server.request.assert_not_called()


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
                # Longer than a collection of the garbage, 0.1 s at times
                ('RETURN_PERIOD', 0.01), ('RETURN_DELAY', 0.5),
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

    async def test_solved_before(self) -> None:
        """A solve done is kept, another match beginning meanwhile."""
        at = time.perf_counter_ns()
        self.client.board.take(
            'match.start', '', {'match': 'm1', 'number': 1, 'total': 5},
        )
        self.client.board.take('session.scramble', 'ann', {'scramble': "R'"})
        await self.client.on_countdown({'seconds': 0, 'at': at})
        for move, clock in (('U', -9), ('R', 9), ('L', 2 * SECOND)):
            await self.client.confide(
                'cube.move', move=move, clock=at + clock, serial=None,
            )
        self.client.board.take('match.result', '', result(ME, 1, match='m1'))
        with (
                patch.object(self.client, 'look_for_arena'),
                patch.object(self.client, 'write_down', AsyncMock()),
        ):
            await self.client.on_gone()
            # Told again by the arena, it is not kept twice
            self.client.keep({'match': 'm1', 'solves': []})
        solve, = self.client.keeper.solves
        self.assertEqual(
            (solve['time'], solve['scramble'], solve['moves']),
            (SECOND, "R'", 'R@0'),
        )

    async def test_unsolved(self) -> None:
        """Nothing is made up of a solve the cut stopped."""
        await self.client.on_countdown(
            {'seconds': 0, 'at': time.perf_counter_ns()},
        )
        with patch.object(self.client, 'look_for_arena'):
            await self.client.on_gone()
        self.assertEqual(self.client.keeper.solves, [])

    async def test_doubts(self) -> None:
        """The times of former matches are still to be judged."""
        doubt = result(BOB, 20, match='m1', verdict='suspect')
        for sid, left in (('ann', 1), ('other', 0)):
            with self.subTest(sid):
                self.client.sid = 'ann'
                self.client.board.take('match.start', '', {
                    'match': 'm1', 'number': 1, 'total': 5,
                })
                self.client.board.take('match.result', '', doubt)
                self.assertEqual(len(self.client.board.pending), 1)
                self.join(sid)
                await self.client.come_in()
                self.assertEqual(len(self.client.board.pending), left)

    async def test_replaced_host(self) -> None:
        """Who came from somewhere else still needs the arena."""
        alone = {**room(), 'players': [line(ME, 'Ann')]}
        self.client.board.take('room.state', '', alone)
        for code, stops in ((4409, 0), (4403, 1)):
            with self.subTest(code):
                self.client.reason = ''
                self.client.hosting = Mock(launcher=Mock(stop=AsyncMock()))
                self.server.opened.close_code = code
                await self.client.on_gone()
                with patch(
                    'term_timer.client.solve.SolveClient.leave', AsyncMock(),
                ):
                    await self.client.leave()
                self.assertEqual(
                    self.client.hosting.launcher.stop.await_count, stops,
                )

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

    async def test_nothing_to_watch(self) -> None:
        """Before anything is known, there is nobody to draw."""
        options = make_options('-b', 'auto')
        screen = WatchScreen(options, Footer('battle', options))
        self.assertEqual(screen.draw_attempt(current_theme(), 80), [])


if __name__ == '__main__':
    unittest.main()
