"""Tests for the rules of a room, a battle in simulated time."""
import json
import math
import random
import unittest
from collections import Counter
from typing import Any
from typing import Final

from term_timer.engine.events import BadInputError
from term_timer.engine.events import EngineError
from term_timer.engine.events import NotAllowedError
from term_timer.engine.events import NotFoundError
from term_timer.engine.events import NotHostError
from term_timer.engine.events import Reason
from term_timer.engine.events import WrongStateError
from term_timer.engine.match import Cause
from term_timer.engine.match import Outcome
from term_timer.engine.room import Kind
from term_timer.engine.room import Role
from term_timer.engine.room import Room
from term_timer.engine.room import RoomEvent
from term_timer.engine.room import RoomPhase
from term_timer.engine.room import Rules
from term_timer.engine.room import Seat
from term_timer.engine.room import battle_average
from term_timer.engine.room import rank_battle
from term_timer.engine.room import rank_match
from term_timer.tests.arena import EPOCH
from term_timer.tests.arena import MS
from term_timer.tests.arena import Table
from term_timer.tests.arena import seconds

# Battles drawn at random, each from its own seed
RANDOM_BATTLES: Final = 300

RANDOM_INPUTS: Final = 120

# Seconds between two matches, unless the host says otherwise
PAUSE: Final = Rules().pause


def seat(player: str, *times: int) -> Seat:
    """
    Give a player their times, 0 for a DNF.

    Returns:
        Their seat.

    """
    return Seat(player, player, Kind.HUMAN, outcomes=[
        Outcome(Cause.SOLVED if time else Cause.LOST, time)
        for time in times
    ])


def play(table: Table, *players: str) -> None:
    """Play a match, a second apart from each other."""
    table.start(*players)
    for player in players:
        table.wait(1)
        table.solve(player)


class TestRules(unittest.TestCase):
    """What the host may ask for."""

    def test_usual(self) -> None:
        """The rules nobody changes are the ones of the contract."""
        self.assertEqual(Rules(), Rules(3, 5, 15, 30, 60, 300, 10))

    def test_refused(self) -> None:
        """A battle nobody could play is refused at the opening."""
        rules: tuple[dict[str, Any], ...] = (
            {'cube_size': 4}, {'matches': 0}, {'matches': 2.5},
            {'matches': True}, {'countdown': 2}, {'start_within': 0},
            {'finish_within': -1}, {'solve_within': math.inf},
            {'pause': math.nan}, {'pause': '5'}, {'pause': None},
        )
        for rule in rules:
            with self.subTest(rule=rule), self.assertRaises(BadInputError):
                Rules(**rule)


class TestRanking(unittest.TestCase):
    """Who wins."""

    def test_average(self) -> None:
        """The averages of the contract, one line per rule."""
        for times, matches, average in (
                # Under five matches, the plain mean
                ([], 3, None), ([10], 3, 10), ([10, 20], 3, 15),
                ([10, 0, 20], 3, 0),
                # From five on, the best and the worst are left out
                ([], 5, None), ([10], 5, None), ([10, 20], 5, None),
                ([10, 20, 60], 5, 20), ([10, 0, 20], 5, 20),
                ([10, 20, 30, 40, 99], 5, 30),
                ([10, 20, 30, 40, 0], 5, 30),
                ([10, 20, 30, 0, 0], 5, 0),
                ([10, 20, 30, 40, 50, 60, 0], 7, 40),
        ):
            with self.subTest(times=times, matches=matches):
                self.assertEqual(battle_average(times, matches), average)

    def test_match(self) -> None:
        """Only the times that count are ranked, the fastest first."""
        self.assertEqual(rank_match({
            'slow': Outcome(Cause.SOLVED, 30),
            'fast': Outcome(Cause.SOLVED, 10),
            'stopped': Outcome(Cause.STOPPED, 5),
            'lost': Outcome(Cause.LOST),
            'refused': Outcome(Cause.SOLVED, 1, (Reason.SERIAL_GAP,)),
        }), ['fast', 'slow'])

    def test_battle(self) -> None:
        """The best average wins, whatever the matches won."""
        standings = rank_battle([
            seat('wins', 10, 10, 90),
            seat('steady', 20, 20, 20),
        ], 3)
        self.assertEqual(standings, [
            {
                'rank': 1, 'player': 'steady', 'name': 'steady',
                'average': 20, 'best': 20, 'wins': 1, 'times': [20, 20, 20],
            },
            {
                'rank': 2, 'player': 'wins', 'name': 'wins',
                'average': 36, 'best': 10, 'wins': 2, 'times': [10, 10, 90],
            },
        ])

    def test_parted_by_the_best(self) -> None:
        """Equal averages, two DNF or none yet: the best time decides."""
        for matches, first, second in (
                (3, (10, 30), (20, 20)),
                (3, (10, 0), (20, 0)),
                (5, (10, 30), (20, 20)),
        ):
            with self.subTest(matches=matches, first=first):
                standings = rank_battle([
                    seat('second', *second), seat('first', *first),
                ], matches)
                self.assertEqual(
                    [(line['player'], line['rank']) for line in standings],
                    [('first', 1), ('second', 2)],
                )

    def test_dnf_behind(self) -> None:
        """A DNF is behind any average, even with a better single."""
        standings = rank_battle([
            seat('dnf', 1, 0), seat('slow', 90, 90),
        ], 3)
        self.assertEqual(standings[0]['player'], 'slow')
        self.assertEqual(standings[1]['average'], 0)

    def test_same_rank(self) -> None:
        """Nothing tells apart two players without any time."""
        standings = rank_battle([
            seat('one', 0), seat('two', 0),
        ], 5)
        self.assertEqual([line['rank'] for line in standings], [1, 1])
        self.assertEqual([line['wins'] for line in standings], [0, 0])


class TableTestCase(unittest.TestCase):
    """People around a table."""

    def assert_causes(self, table: Table, **causes: str) -> None:
        """Check how the match ended for everyone it ended for."""
        self.assertEqual(table.causes, causes)


class TestWaiting(TableTestCase):
    """The room, before a battle."""

    def test_host(self) -> None:
        """The first human is the host, a bot never is."""
        table = Table()
        table.join('robo', bot=True)
        self.assertEqual(table.room.host, '')
        table.join('ann', watch=True)
        table.join('bob')
        self.assertEqual(table.room.host, 'ann')

    def test_state(self) -> None:
        """What is told of the room is what the contract says."""
        table = Table()
        table.join('ann')
        table.join('eve', watch=True)
        self.assertEqual(table.room.snapshot['room.state'], {
            'room': 'K7QM', 'name': 'Test', 'phase': 'waiting',
            'host': 'ann',
            'rules': {
                'cube_size': 3, 'matches': 5, 'countdown': 15,
                'start_within': 30, 'finish_within': 60,
                'solve_within': 300, 'pause': 10,
            },
            'players': [
                {
                    'player': 'ann', 'name': 'Ann', 'kind': 'human',
                    'role': 'player', 'ready': False, 'sid': 's-ann',
                    'away': None,
                },
                {
                    'player': 'eve', 'name': 'Eve', 'kind': 'human',
                    'role': 'spectator', 'ready': False, 'sid': None,
                    'away': None,
                },
            ],
        })

    def test_everyone_ready(self) -> None:
        """A battle starts once all are ready, two at least."""
        table = Table()
        for player in ('ann', 'bob'):
            table.join(player)
            table.plug(player)
            table.ready('ann')
            self.assertEqual(table.room.phase, 'waiting')
        table.join('eve', watch=True)
        table.ready('bob')
        self.assertEqual(table.room.phase, 'running')
        self.assertEqual(
            table.room.snapshot['match.start'],
            {'match': 'm1', 'number': 1, 'total': 5},
        )

    def test_not_able(self) -> None:
        """Ready takes a cube and a clock, and to play."""
        table = Table()
        table.join('ann')
        table.join('eve', watch=True)
        for player in ('ann', 'eve'):
            with self.assertRaises(NotAllowedError):
                table.ready(player)
        table.hear(table.room.tell_clock('ann', 0, table.now))
        with self.assertRaises(NotAllowedError):
            table.ready('ann')
        table.plug('ann')
        table.ready('ann')
        with self.assertRaises(NotAllowedError):
            table.room.act('eve', lambda engine: engine.detach(), table.now)

    def test_ready_without_a_cube(self) -> None:
        """Losing the cube before the battle, one is not ready."""
        table = Table()
        for player in ('ann', 'bob'):
            table.join(player)
            table.plug(player)
        table.ready('ann')
        table.hear(table.room.act(
            'ann', lambda engine: engine.lose_source(), table.now,
        ))
        self.assertFalse(table.room.members['ann'].ready)
        table.ready('bob')
        self.assertEqual(table.room.phase, 'waiting')

    def test_removed(self) -> None:
        """The one never ready goes, and the others play."""
        table = Table()
        for player in ('ann', 'bob', 'eve'):
            table.join(player)
            table.plug(player)
        table.ready('ann', 'bob')
        self.assertEqual(table.room.phase, 'waiting')

        table.hear(table.room.remove('ann', 'eve', table.now))
        self.assertEqual(table.room.phase, 'running')
        self.assertEqual(
            table.data('session.end', 'eve'), [{'reason': 'closed'}],
        )

    def test_remove_refused(self) -> None:
        """Only the host removes, somebody else, who is there."""
        table = Table()
        table.join('ann')
        table.join('bob')
        for host, player, error in (
                ('bob', 'ann', NotHostError),
                ('ann', 'ann', NotAllowedError),
                ('ann', 'eve', NotFoundError),
        ):
            with self.subTest(host=host, player=player):
                with self.assertRaises(error):
                    table.room.remove(host, player, table.now)
                self.assertEqual(len(table.room.members), 2)

    def test_spectator_plays(self) -> None:
        """Whoever watched may play, before the battle only."""
        table = Table()
        table.join('eve', watch=True)
        table.battle('ann', 'bob')
        with self.assertRaises(WrongStateError):
            table.join('eve')
        with self.assertRaises(WrongStateError):
            table.join('joe')

        table = Table()
        table.join('eve', watch=True)
        table.join('eve')
        self.assertEqual(table.room.members['eve'].sid, 's-eve')

    def test_spectator_plays_on_another_clock(self) -> None:
        """Coming to play forgets the clock of the former connection."""
        table = Table()
        table.join('eve', watch=True)
        table.room.tell_clock('eve', seconds(9), table.now)
        table.join('eve')
        self.assertIsNone(table.room.members['eve'].offset)

    def test_player_without_a_session(self) -> None:
        """A new player needs an engine."""
        table = Table()
        with self.assertRaises(BadInputError):
            table.room.join('ann', 'Ann', table.now)
        self.assertEqual(table.room.members, {})

    def test_not_without_a_scramble(self) -> None:
        """A match waits for its scramble."""
        table = Table()
        table.battle('bob', 'ann')
        table.room.scramble = None
        self.assertFalse(table.room.start_match())

    def test_closed_with_a_spectator(self) -> None:
        """Closing a room ends the sessions of those having one."""
        table = Table()
        table.join('bob')
        table.join('ann')
        table.room.members['ann'].engine = None
        table.room.close()
        self.assertEqual(table.room.phase, 'closed')

    def test_seat_without_an_engine(self) -> None:
        """A seat held without an engine is a bug, which is told."""
        table = Table()
        table.battle('bob', 'ann')
        table.room.members['ann'].engine = None
        with self.assertRaisesRegex(RuntimeError, 'without an engine'):
            table.room.playing_member(table.room.seats['ann'])


class TestScrambling(TableTestCase):
    """Everyone scrambles, and is waited for a while."""

    def test_together(self) -> None:
        """The same scramble comes to all at once."""
        table = Table()
        table.battle('ann', 'bob')
        shown = table.data('session.scramble')
        self.assertEqual(len(shown), 2)
        self.assertEqual(shown[0]['facelets'], shown[1]['facelets'])

    def test_common_inspection(self) -> None:
        """The inspection starts once all are scrambled."""
        table = Table()
        table.battle('ann', 'bob')
        table.scramble('ann')
        table.wait(12)
        self.assertEqual(table.phase, 'scrambling')
        table.scramble('bob')
        self.assertEqual(table.phase, 'inspecting')

    def test_start_within(self) -> None:
        """Once a human is done, the others have their own seconds."""
        table = Table()
        table.battle('ann', 'bob', 'eve')
        table.wait(100)
        table.scramble('ann')
        self.assertEqual(
            table.room.snapshot['match.state'], {
                'match': 'm1', 'phase': 'scrambling',
                'until': EPOCH + (table.now + seconds(30)) / seconds(1),
                'waiting': ['bob', 'eve'],
            },
        )
        table.wait(29)
        table.scramble('bob')
        table.wait(0.999)
        self.assert_causes(table)
        table.wait(0.001)
        self.assert_causes(table, eve='not_scrambled')
        self.assertEqual(table.phase, 'inspecting')

    def test_bots_wait(self) -> None:
        """A bot being done hurries nobody."""
        table = Table()
        table.battle('ann', 'bob', bots=('robo',))
        table.scramble('robo')
        table.wait(299)
        self.assert_causes(table)
        table.wait(1)
        self.assert_causes(table, ann='not_scrambled', bob='not_scrambled')

    def test_nobody_scrambles(self) -> None:
        """A match nobody plays ends all the same."""
        table = Table()
        table.battle('ann', 'bob')
        table.wait(300)
        self.assertEqual(table.phase, 'over')
        self.assertEqual(table.data('match.end')[0]['ranking'], [])
        self.assertEqual(table.data('match.end')[0]['solves'], [
            {'player': 'ann', 'facelets': ''},
            {'player': 'bob', 'facelets': ''},
        ])

    def test_no_clock(self) -> None:
        """A player who cannot be told the GO is waited for."""
        table = Table()
        table.battle('ann', 'bob')
        table.room.members['bob'].offset = None
        table.scramble('ann', 'bob')
        self.assertEqual(table.phase, 'scrambling')
        table.hear(table.room.tell_clock('bob', 5, table.now))
        self.assertEqual(table.phase, 'inspecting')

    def test_scramble_missing(self) -> None:
        """A match waits for its scramble, and nothing turns in circles."""
        table = Table()
        room = table.room
        for player in ('ann', 'bob'):
            table.join(player)
            table.plug(player)
        room.scramble = None
        events = [
            event for player in ('ann', 'bob')
            for event in room.set_ready(player, table.now, ready=True)
        ]
        self.assertIsNotNone(room.demand)
        self.assertEqual(room.phase, 'waiting')
        self.assertIsNone(room.deadline)
        table.hear(events)
        self.assertEqual(room.phase, 'running')


class TestInspecting(TableTestCase):
    """The countdown, common to everyone."""

    def test_own_clock(self) -> None:
        """Each player is told the GO on their clock, and alone."""
        table = Table()
        table.battle('ann', 'bob')
        table.scramble('ann', 'bob')
        go_date = table.now + seconds(15)
        told = [
            event for event in table.told
            if event.topic == 'session.countdown'
        ]
        self.assertEqual(told, [
            RoomEvent(
                'session.countdown',
                {'seconds': 15, 'at': go_date + table.offsets[player]},
                f's-{ player }', private=True,
            )
            for player in ('ann', 'bob')
        ])

    def test_put_off(self) -> None:
        """A false start suspends the countdown, and only that."""
        table = Table()
        table.battle('ann', 'bob')
        table.scramble('ann', 'bob')
        table.wait(5)
        table.turn('bob', 'F')
        self.assertEqual(table.phase, 'scrambling')
        self.assertEqual(table.engine('ann').state, 'scrambled')
        for player in ('ann', 'bob'):
            self.assertEqual(
                table.data('session.countdown', player)[-1],
                {'seconds': 10, 'at': None},
            )

        table.wait(4)
        table.scramble('bob')
        self.assertEqual(table.phase, 'inspecting')
        self.assertEqual(
            table.data('session.countdown', 'ann')[-1], {
                'seconds': 10,
                'at': table.now + seconds(10) + table.offsets['ann'],
            },
        )

    def test_shortest(self) -> None:
        """A GO put off at the last moment is told ahead again."""
        table = Table()
        table.battle('ann', 'bob')
        table.scramble('ann', 'bob')
        table.wait(14.5)
        table.turn('bob', 'F')
        table.scramble('bob')
        self.assertEqual(
            table.data('session.countdown', 'bob')[-1]['seconds'], 3,
        )

    def test_own_seconds(self) -> None:
        """Only who turned pays, from what they had left."""
        table = Table()
        table.battle('ann', 'bob', 'eve')
        table.scramble('ann')
        table.wait(20)
        table.scramble('bob', 'eve')
        table.wait(5)
        table.turn('bob', 'F')
        table.wait(9.9)
        self.assert_causes(table)
        table.wait(0.1)
        self.assert_causes(table, bob='not_scrambled')
        self.assertEqual(table.phase, 'inspecting')

    def test_not_for_ever(self) -> None:
        """Turning again and again puts the GO off for a while only."""
        table = Table()
        table.battle('ann', 'bob')
        table.scramble('ann', 'bob')
        for _ in range(200):
            table.wait(2.9)
            if table.causes:
                break
            table.turn('bob', 'F')
            table.scramble('bob')
        self.assert_causes(table, bob='not_scrambled')
        self.assertLess(table.now, seconds(50 + 310))

    def test_cube_lost(self) -> None:
        """A cube lost before the GO puts it off, and may come back."""
        table = Table()
        table.battle('ann', 'bob')
        table.scramble('ann', 'bob')
        table.hear(table.room.act(
            'bob', lambda engine: engine.lose_source(), table.now,
        ))
        self.assertEqual(table.phase, 'scrambling')
        table.wait(20)
        table.plug('bob')
        table.scramble('bob')
        self.assertEqual(table.phase, 'inspecting')

    def test_left(self) -> None:
        """Someone leaving during the inspection does not move the GO."""
        table = Table()
        table.battle('ann', 'bob', 'eve')
        table.scramble('ann', 'bob', 'eve')
        table.wait(5)
        table.hear(table.room.leave('eve', table.now))
        table.wait(10)
        self.assertEqual(table.phase, 'solving')
        self.assert_causes(table, eve='left')


class TestSolving(TableTestCase):
    """From the GO to the last result."""

    def test_go(self) -> None:
        """The time runs for everyone from the date announced."""
        table = Table()
        table.battle('ann', 'bob')
        table.start('ann', 'bob')
        self.assertEqual(table.phase, 'solving')
        for player in ('ann', 'bob'):
            self.assertEqual(
                table.data('session.state', player)[-1]['at'],
                table.data('session.countdown', player)[-1]['at'],
            )

    def test_result(self) -> None:
        """Reaction included, the network excluded."""
        table = Table()
        table.battle('ann', 'bob')
        table.start('ann', 'bob')
        table.wait(0.4)
        table.turn(
            'ann', table.solution('ann'), step=100 * MS, late=0,
        )
        self.assertEqual(table.data('match.result'), [{
            'match': 'm1', 'player': 'ann', 'time': 800 * MS, 'flag': '',
            'cause': 'solved', 'verdict': 'verified', 'reasons': [],
            'ruling': None,
        }])

        table.turn('bob', table.solution('bob'), late=50 * MS)
        self.assertEqual(
            table.data('match.result')[-1]['time'], 950 * MS,
        )

    def test_on_its_way(self) -> None:
        """A move made before the GO and heard after is no false start."""
        table = Table()
        table.battle('ann', 'bob')
        table.scramble('ann', 'bob')
        table.wait(14.99)
        table.turn('bob', 'F', late=30 * MS)
        self.assertEqual(table.phase, 'solving')
        self.assertEqual(table.engine('bob').state, 'solving')

    def test_heard_ahead(self) -> None:
        """A start heard a hair before the GO is the GO for all."""
        table = Table()
        table.battle('ann', 'bob')
        table.scramble('ann', 'bob')
        table.wait(14.99)
        # A clock measured 20 ms wrong
        table.offsets['bob'] += 20 * MS
        table.turn('bob', 'F')
        self.assertEqual(table.phase, 'solving')
        self.assertEqual(table.engine('ann').state, 'solving')
        self.assert_causes(table)

    def test_finish_within(self) -> None:
        """Once a human is done, the others have a minute."""
        table = Table()
        table.battle('ann', 'bob', bots=('robo',))
        table.start('ann', 'bob', 'robo')
        table.solve('robo')
        table.wait(100)
        table.solve('ann')
        table.wait(59.999)
        self.assertEqual(table.phase, 'solving')
        table.wait(0.001)
        self.assert_causes(
            table, robo='solved', ann='solved', bob='too_long',
        )
        self.assertEqual(table.phase, 'over')

    def test_given_up(self) -> None:
        """Giving up hurries nobody."""
        table = Table()
        table.battle('ann', 'bob')
        table.start('ann', 'bob')
        table.turn('ann', 'F')
        table.hear(table.room.act(
            'ann', lambda engine: engine.stop('ann', 0), table.now,
        ))
        table.wait(200)
        self.assert_causes(table, ann='stopped')

    def test_solve_within(self) -> None:
        """A solve nobody ends is ended."""
        table = Table()
        table.battle('ann', 'bob')
        table.start('ann', 'bob')
        table.wait(300)
        self.assert_causes(table, ann='too_long', bob='too_long')

    def test_moves_held_back(self) -> None:
        """The moves of a player come out once everyone is done."""
        table = Table()
        table.battle('ann', 'bob')
        table.start('ann', 'bob')
        table.solve('ann')
        self.assertNotIn('"moves"', json.dumps(table.told))
        table.solve('bob')
        solves = table.data('match.end')[0]['solves']
        self.assertEqual([len(solve['moves']) for solve in solves], [4, 4])

    def test_steps(self) -> None:
        """The others hear of the steps while the solve runs."""
        table = Table(steps=True)
        table.battle('ann', 'bob')
        table.start('ann', 'bob')
        table.solve('ann')
        self.assertTrue(table.data('session.step', 'ann'))

    def test_refusal_keeps_what_was_due(self) -> None:
        """An input refused after the GO does not swallow the GO."""
        table = Table()
        table.battle('ann', 'bob')
        table.scramble('ann', 'bob')
        late = table.now + seconds(16)
        with self.assertRaises(NotAllowedError):
            table.room.act('ann', lambda engine: engine.skip(), late)
        told = table.room.advance(late)
        self.assertIn('solving', [
            event.data.get('phase') for event in told
        ])


class TestBattle(TableTestCase):
    """Match after match."""

    def test_whole(self) -> None:
        """Five matches, a ranking, then a return match."""
        table = Table()
        table.battle('ann', 'bob')
        for number in range(1, 6):
            self.assertEqual(
                table.room.snapshot['match.start']['number'], number,
            )
            play(table, 'ann', 'bob')
            table.wait(PAUSE)

        result = table.data('room.result')
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['reason'], 'completed')
        self.assertEqual(
            [
                (line['player'], line['wins'], line['average'])
                for line in result[0]['standings']
            ],
            [('ann', 5, seconds(1)), ('bob', 0, seconds(2))],
        )
        self.assertEqual(table.room.phase, 'waiting')
        self.assertFalse(table.room.members['ann'].ready)

        table.ready('ann', 'bob')
        self.assertEqual(table.room.phase, 'running')
        self.assertNotIn('room.result', table.room.snapshot)
        self.assertEqual(
            table.room.snapshot['match.start'],
            {'match': 'm6', 'number': 1, 'total': 5},
        )

    def test_result_at_once(self) -> None:
        """Nobody waits for the ranking after the last match."""
        table = Table(Rules(matches=1))
        table.battle('ann', 'bob')
        play(table, 'ann', 'bob')
        self.assertEqual(len(table.data('room.result')), 1)
        self.assertIsNone(table.room.snapshot['match.state']['until'])

    def test_held(self) -> None:
        """A player holds the next match, for a while."""
        table = Table()
        table.battle('ann', 'bob')
        play(table, 'ann', 'bob')
        table.hear(table.room.set_ready('bob', table.now, ready=False))
        state = table.room.snapshot['match.state']
        self.assertEqual(state['waiting'], ['bob'])
        self.assertEqual(
            state['until'],
            EPOCH + (table.now + seconds(120 + PAUSE)) / seconds(1),
        )
        table.wait(60)
        self.assertEqual(table.phase, 'over')
        table.ready('bob')
        self.assertEqual(table.phase, 'scrambling')

    def test_held_once(self) -> None:
        """Past the delay the match starts, and the next is not held."""
        table = Table()
        table.battle('ann', 'bob')
        play(table, 'ann', 'bob')
        table.hear(table.room.set_ready('bob', table.now, ready=False))
        table.wait(119.9 + PAUSE)
        self.assertEqual(table.phase, 'over')
        table.wait(0.1)
        self.assertEqual(table.phase, 'scrambling')
        self.assertTrue(table.room.members['bob'].ready)

        play(table, 'ann', 'bob')
        table.wait(PAUSE)
        self.assertEqual(table.phase, 'scrambling')


class TestAbsences(TableTestCase):
    """Nothing waits without a limit."""

    def test_seat_kept(self) -> None:
        """A player lost in a solve has a DNF, and their seat."""
        table = Table()
        table.battle('ann', 'bob')
        table.start('ann', 'bob')
        table.hear(table.room.lose('bob', table.now))
        self.assert_causes(table, bob='lost')
        self.assertEqual(
            table.room.snapshot['room.state']['players'][1]['away'],
            EPOCH + (table.now + seconds(120)) / seconds(1),
        )
        table.solve('ann')
        table.wait(PAUSE)
        self.assertEqual(table.phase, 'scrambling')

        table.join('bob')
        table.plug('bob')
        table.scramble('ann', 'bob')
        self.assertEqual(table.phase, 'inspecting')
        self.assertIsNone(
            table.room.snapshot['room.state']['players'][1]['away'],
        )

    def test_seat_given_up(self) -> None:
        """Past the delay the matches left are lost, for them alone."""
        table = Table()
        table.battle('ann', 'bob', 'eve')
        table.hear(table.room.lose('eve', table.now))
        table.wait(119.9)
        self.assert_causes(table)
        table.wait(0.1)
        self.assert_causes(table, eve='left')

        for _ in range(5):
            table.start('ann', 'bob')
            table.solve('ann')
            table.solve('bob')
            table.wait(PAUSE)
        result = table.data('room.result')[0]
        self.assertEqual(result['reason'], 'completed')
        self.assertEqual(result['standings'][-1]['name'], 'Eve')
        self.assertEqual(result['standings'][-1]['times'], [0] * 5)

    def test_taken_over(self) -> None:
        """Coming back while still believed there loses the solve only."""
        table = Table()
        table.battle('ann', 'bob')
        table.start('ann', 'bob')
        table.join('bob')
        self.assert_causes(table, bob='lost')
        self.assertIsNone(table.engine('bob').cube)
        self.assertIsNone(table.room.members['bob'].offset)
        self.assertEqual(len(table.data('session.state', 'bob')), 9)

    def test_alone(self) -> None:
        """The last one ends the match under way, then the battle."""
        table = Table()
        table.battle('ann', 'bob')
        table.start('ann', 'bob')
        table.hear(table.room.leave('bob', table.now))
        self.assertEqual(table.room.phase, 'running')
        table.wait(1)
        table.solve('ann')
        self.assertEqual(table.room.phase, 'waiting')
        result = table.data('room.result')[0]
        self.assertEqual(result['reason'], 'abandoned')
        self.assertEqual(
            [line['times'] for line in result['standings']],
            [[seconds(1)], [0]],
        )

    def test_alone_in_the_pause(self) -> None:
        """Between two matches, the battle ends at once."""
        table = Table()
        table.battle('ann', 'bob')
        table.start('ann', 'bob')
        table.solve('ann')
        table.solve('bob')
        table.hear(table.room.leave('bob', table.now))
        self.assertEqual(table.room.phase, 'waiting')
        self.assertEqual(
            table.data('room.result')[0]['reason'], 'abandoned',
        )

    def test_back_to_watch(self) -> None:
        """Whoever gave their seat up may watch, and has no seat."""
        table = Table()
        table.battle('ann', 'bob', 'eve')
        table.hear(table.room.leave('eve', table.now))
        table.join('eve', watch=True)
        for _ in range(2):
            table.start('ann', 'bob')
            table.solve('ann')
            table.solve('bob')
            self.assert_causes(
                table, ann='solved', bob='solved', eve='left',
            )
            table.wait(PAUSE)

    def test_removed_while_solving(self) -> None:
        """The host removes someone in the middle of a match."""
        table = Table()
        table.battle('ann', 'bob', 'eve')
        table.start('ann', 'bob', 'eve')
        table.turn('eve', 'F')
        table.hear(table.room.remove('ann', 'eve', table.now))
        self.assert_causes(table, eve='left')
        self.assertNotIn('eve', table.room.members)

    def test_host_moves_on(self) -> None:
        """The oldest human who is there becomes the host."""
        table = Table()
        table.join('ann')
        table.join('robo', bot=True)
        table.join('bob')
        table.join('eve')
        table.hear(table.room.lose('bob', table.now))
        table.hear(table.room.leave('ann', table.now))
        self.assertEqual(table.room.host, 'eve')
        table.hear(table.room.lose('eve', table.now))
        table.wait(119)
        self.assertEqual(table.room.host, 'eve')

    def test_empty(self) -> None:
        """Bots alone do not keep a room open."""
        table = Table()
        table.battle('ann', bots=('robo', 'droid'))
        table.hear(table.room.leave('ann', table.now))
        table.wait(119.9)
        self.assertEqual(table.room.phase, 'running')
        table.wait(0.1)
        self.assertEqual(table.room.phase, 'closed')
        self.assertIsNone(table.room.deadline)
        self.assertIsNone(table.room.demand)
        self.assertEqual(len(table.data('session.end')), 3)
        with self.assertRaises(WrongStateError):
            table.join('ann')

    def test_back_in_time(self) -> None:
        """A human coming back keeps the room open."""
        table = Table()
        table.join('ann')
        table.hear(table.room.lose('ann', table.now))
        table.wait(119)
        table.join('ann')
        table.wait(500)
        self.assertEqual(table.room.phase, 'waiting')


class Storm:
    """A battle where anything may happen, drawn from a seed."""

    def __init__(self, seed: int) -> None:
        """
        Bring people in.

        Args:
            seed: What everything is drawn from.

        """
        self.random = random.Random(seed)  # ruff: ignore[suspicious-non-cryptographic-random-usage]
        self.table = Table(Rules(
            matches=self.random.choice((1, 2, 3, 5)),
            pause=self.random.choice((0, 5)),
        ))
        self.people = ['ann', 'bob', 'eve', 'robo'][
            :self.random.randint(2, 4)
        ]
        for player in self.people:
            self.table.join(player, bot=player == 'robo')
            self.table.plug(player)
        self.table.ready(*self.people)

    def act(self) -> None:
        """Do something, sensible more often than not."""
        table, room = self.table, self.table.room
        player = self.random.choice(self.people)

        action = self.random.choices(
            (
                'scramble', 'solve', 'turn', 'wait', 'deadline', 'stop',
                'unplug', 'plug', 'lose', 'join', 'watch', 'leave',
                'remove', 'ready', 'hold',
            ),
            (30, 25, 8, 10, 25, 2, 2, 8, 2, 8, 1, 0.5, 0.5, 8, 2),
        )[0]

        if action == 'wait':
            table.wait(self.random.choice((0.001, 0.4, 3, 20)))
        elif action == 'deadline':
            if room.deadline is not None:
                table.now = room.deadline
                table.hear(room.advance(table.now))
        elif action == 'lose':
            table.hear(room.lose(player, table.now))
        elif action in {'join', 'watch'}:
            table.join(
                player, bot=player == 'robo', watch=action == 'watch',
            )
        elif action == 'leave':
            table.hear(room.leave(player, table.now))
        elif action == 'remove':
            table.hear(room.remove(
                self.random.choice(self.people), player, table.now,
            ))
        elif action in {'ready', 'hold'}:
            table.hear(room.set_ready(
                player, table.now, ready=action == 'ready',
            ))
        elif player in room.members:
            self.handle(action, player)

    def handle(self, action: str, player: str) -> None:
        """
        Do something with a cube.

        Args:
            action: What to do.
            player: Whose cube it is.

        """
        table, room = self.table, self.table.room
        engine = room.members[player].engine

        if action == 'plug':
            table.plug(player)
        elif action == 'unplug':
            table.hear(room.act(
                player, lambda engine: engine.lose_source(), table.now,
            ))
        elif action == 'stop':
            table.hear(room.act(
                player, lambda engine: engine.stop(player, 0), table.now,
            ))
        elif engine is None or player not in table.offsets:
            return
        elif action == 'turn':
            table.turn(
                player, self.random.choice(('U', "F'", 'R2')),
                late=self.random.choice((0, 5 * MS, 700 * MS)),
            )
        elif action == 'scramble' and engine.state == 'scrambling':
            table.scramble(player)
        elif action == 'solve' and engine.state == 'solving':
            table.solve(player)


class TestStorms(unittest.TestCase):
    """Whatever happens, a battle goes to its end."""

    def check(self, storm: Storm) -> None:
        """Check what holds between two inputs, whatever they are."""
        table, room = storm.table, storm.table.room

        for member in room.members.values():
            if member.engine is not None:
                self.assertIsNone(member.engine.demand)
        self.assertTrue(room.deadline is None or room.deadline > table.now)
        self.assertEqual(room.advance(table.now), [])
        if room.phase is RoomPhase.RUNNING:
            self.assertIsNotNone(room.deadline)

    def check_story(self, told: list[RoomEvent]) -> int:
        """
        Read all that was told, the way a client does.

        Returns:
            How many matches went to their end.

        """
        ended = 0
        results: Counter[str] = Counter()
        match = ''

        for event in told:
            data = event.data
            if event.topic == 'match.start':
                self.assertEqual(match, '')
                match = data['match']
                results.clear()
            elif event.topic == 'match.result':
                self.assertEqual(data['match'], match)
                self.assertEqual(
                    data['flag'], '' if data['cause'] == 'solved' else 'DNF',
                )
                results[data['player']] += 1
            elif event.topic == 'match.end':
                self.assertEqual(data['match'], match)
                self.assertEqual(
                    results,
                    Counter(line['player'] for line in data['standings']),
                )
                self.assertEqual(set(results.values()), {1})
                match = ''
                ended += 1
            elif event.topic == 'room.result':
                self.assertEqual(match, '')
            elif event.sid:
                self.assertNotIn('moves', data)

        return ended

    def run_storm(self, seed: int) -> int:
        """
        Play a battle, then let everyone fall asleep.

        Returns:
            How many matches went to their end.

        """
        storm = Storm(seed)
        table, room = storm.table, storm.table.room

        for _ in range(RANDOM_INPUTS):
            try:
                storm.act()
            except EngineError:
                table.hear(room.advance(table.now))
            self.check(storm)

        # Nobody does anything any more: each match has its limits
        rules = table.rules
        longest = rules.matches * (
            rules.solve_within * 2 + rules.countdown + rules.start_within
            + rules.pause + 120
        )
        asleep = table.now
        while room.phase is RoomPhase.RUNNING:
            date = room.deadline
            if date is None:
                self.fail('A battle nothing will ever end')
            table.now = date
            table.hear(room.advance(date))
            self.check(storm)
            self.assertLess(table.now - asleep, seconds(longest))

        return self.check_story(table.told)

    def test_storms(self) -> None:
        """Every battle ends, with a result per player and per match."""
        ended = 0
        for seed in range(RANDOM_BATTLES):
            with self.subTest(seed=seed):
                ended += self.run_storm(seed)

        # Or the storms are too strong to say anything
        self.assertGreater(ended, RANDOM_BATTLES)


class TestSnapshot(unittest.TestCase):
    """What someone coming late is given."""

    def test_topics(self) -> None:
        """A snapshot has the last state told, and no news."""
        table = Table(Rules(matches=1))
        table.battle('ann', 'bob')
        table.start('ann', 'bob')
        self.assertEqual(
            set(table.room.snapshot),
            {'room.state', 'match.start', 'match.state'},
        )
        table.solve('ann')
        table.solve('bob')
        self.assertEqual(
            set(table.room.snapshot), {
                'room.state', 'room.result',
                'match.start', 'match.state', 'match.end',
            },
        )
        for topic, data in table.room.snapshot.items():
            self.assertEqual(data, table.data(topic)[-1])

    def test_as_json(self) -> None:
        """Everything told goes through the network."""
        table = Table(Rules(matches=1))
        table.battle('ann', 'bob')
        table.start('ann', 'bob')
        table.solve('ann')
        table.solve('bob')
        for event in table.told:
            self.assertEqual(json.loads(json.dumps(event.data)), event.data)


class TestOldestRoom(unittest.TestCase):
    """A room nobody ever comes to."""

    def test_nobody(self) -> None:
        """It closes by itself."""
        room = Room('K7QM', 'Test', Rules(), 0)
        self.assertEqual(room.deadline, seconds(120))
        room.advance(seconds(120))
        self.assertEqual(room.phase, 'closed')

    def test_watched_only(self) -> None:
        """A human watching keeps it open."""
        room = Room('K7QM', 'Test', Rules(), 0)
        room.join('eve', 'Eve', 0, role=Role.SPECTATOR)
        self.assertIsNone(room.deadline)
        room.lose('eve', 0)
        self.assertEqual(room.deadline, seconds(120))
