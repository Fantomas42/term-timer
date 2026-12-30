"""Tests for the rules of a match, seen from one cube."""
import unittest
from typing import TYPE_CHECKING

from cubing_algs.parsing import parse_moves
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.vcube import VCube

from term_timer.constants import SECOND
from term_timer.engine.checks import GO_TOLERANCE
from term_timer.engine.events import Event
from term_timer.engine.events import NotAllowedError
from term_timer.engine.events import Reason
from term_timer.engine.events import WrongStateError
from term_timer.engine.match import Cause
from term_timer.engine.match import MatchEngine
from term_timer.engine.match import Outcome
from term_timer.engine.session import SessionOptions
from term_timer.tests.arena import MS

if TYPE_CHECKING:
    from collections.abc import Callable

SCRAMBLE = "R U R' U'"

SOLUTION = "U R U' R'"

# The GO, on the clock of the player and on the one of the arena
AT = 100 * SECOND
GO = 7 * SECOND


def topics(events: list[Event]) -> list[str]:
    """
    Sum events up.

    Returns:
        The topics, with the state of those entering one.

    """
    return [
        str(event.data.get('state', event.topic)) for event in events
    ]


class MatchTestCase(unittest.TestCase):
    """A player with a cube, in a match."""

    def setUp(self) -> None:
        """Open the session of a player."""
        self.engine = MatchEngine(SessionOptions(total=5))
        self.engine.open()
        self.engine.attach('c1', SOLVED_FACELETS_3x3x3, 'GAN')

    def turn(self, moves: str, clock: int = 0) -> list[Event]:
        """
        Turn the cube, a move every 100 ms from a date on.

        Returns:
            What the engine told.

        """
        events = []
        for rank, move in enumerate(moves.split()):
            events += self.engine.move(move, clock + rank * 100 * MS)

        return events

    def inspect(self) -> None:
        """Go up to the inspection."""
        self.engine.play(parse_moves(SCRAMBLE), 1)
        self.turn(SCRAMBLE)
        self.engine.inspect(AT, GO, 15)

    def start(self) -> None:
        """Go up to the GO."""
        self.inspect()
        self.engine.go()

    @property
    def outcome(self) -> Outcome:
        """
        What the match was worth.

        Raises:
            AssertionError: It is not over.

        """
        outcome = self.engine.outcome
        if outcome is None:
            msg = 'The match is not over'
            raise AssertionError(msg)

        return outcome


class TestBeforeGo(MatchTestCase):
    """What happens before the time runs."""

    def test_nothing_before_a_match(self) -> None:
        """Without a match there is nothing to do, nor to demand."""
        self.assertEqual(self.engine.state, 'init')
        self.assertIsNone(self.engine.demand)
        self.assertEqual(self.turn("R R'"), [])

    def test_scrambled_lasts(self) -> None:
        """A scrambled cube waits for the others."""
        events = self.engine.play(parse_moves(SCRAMBLE), 3)
        self.assertEqual(topics(events), ['session.scramble', 'scrambling'])
        self.assertEqual(events[0].data['index'], 3)
        self.assertEqual(events[0].data['total'], 5)

        events = self.turn(SCRAMBLE)
        self.assertEqual(topics(events)[-1], 'scrambled')
        self.assertTrue(self.engine.is_scrambled)

    def test_already_scrambled(self) -> None:
        """A cube in the right state has nothing left to turn."""
        self.turn(SCRAMBLE)
        events = self.engine.play(parse_moves(SCRAMBLE), 1)
        self.assertEqual(topics(events)[-1], 'scrambled')

    def test_false_start_scrambled(self) -> None:
        """A move too many gives the way back to the same scramble."""
        self.engine.play(parse_moves(SCRAMBLE), 1)
        self.turn(SCRAMBLE)

        events = self.turn('F')
        self.assertEqual(topics(events), ['session.scramble', 'scrambling'])
        self.assertEqual(
            events[0].data['scramble'], str(parse_moves(SCRAMBLE)),
        )
        self.assertEqual(events[0].data['oriented'], "F'")

        self.assertEqual(topics(self.turn("F'"))[-1], 'scrambled')

    def test_false_start_inspecting(self) -> None:
        """Turning before the GO is no start."""
        self.inspect()
        events = self.turn('F', AT - 1)
        self.assertEqual(topics(events), ['session.scramble', 'scrambling'])
        self.assertIsNone(self.engine.outcome)

    def test_inspection(self) -> None:
        """An inspection tells what it lasts, and may be put off."""
        self.engine.play(parse_moves(SCRAMBLE), 1)
        self.turn(SCRAMBLE)
        events = self.engine.inspect(AT, GO, 4.5)
        self.assertEqual(topics(events), ['inspecting'])
        self.assertEqual(events[0].data['countdown'], 4.5)
        self.assertEqual(topics(self.engine.hold()), ['scrambled'])

    def test_rotation(self) -> None:
        """Turning the whole cube to look at it is no false start."""
        self.inspect()
        self.assertEqual(self.engine.rotation('x', AT - SECOND), [])
        self.assertEqual(self.engine.state, 'inspecting')

    def test_source_lost(self) -> None:
        """A lost cube is waited for, and finds the scramble again."""
        for lose in (self.engine.lose_source, self.engine.detach):
            with self.subTest(lose=lose.__name__):
                self.engine.play(parse_moves(SCRAMBLE), 1)
                self.assertEqual(topics(lose()), ['init'])
                self.assertIsNone(self.engine.outcome)

                events = self.engine.attach('c2', SOLVED_FACELETS_3x3x3)
                self.assertEqual(
                    topics(events), ['session.scramble', 'scrambling'],
                )

    def test_no_cube(self) -> None:
        """A match starts without a cube, and never by hand."""
        self.engine.detach()
        self.assertEqual(self.engine.play(parse_moves(SCRAMBLE), 1), [])
        self.assertEqual(self.engine.state, 'init')
        with self.assertRaises(WrongStateError):
            self.engine.detach()

    def test_fail(self) -> None:
        """Whoever is not scrambled has a result, and no time."""
        self.engine.play(parse_moves(SCRAMBLE), 1)
        self.assertEqual(
            topics(self.engine.fail(Cause.NOT_SCRAMBLED)), ['init'],
        )
        self.assertEqual(self.outcome, Outcome(Cause.NOT_SCRAMBLED))
        self.assertEqual(self.outcome.as_solve, {'facelets': ''})

        # A cube coming too late has nothing to scramble any more
        self.engine.lose_source()
        self.assertEqual(
            self.engine.attach('c2', SOLVED_FACELETS_3x3x3), [],
        )

    def test_fail_without_a_cube(self) -> None:
        """A cube found after the match is over is shown nothing of it."""
        self.engine.lose_source()
        self.engine.play(parse_moves(SCRAMBLE), 1)
        self.assertEqual(self.engine.fail(Cause.NOT_SCRAMBLED), [])
        self.assertEqual(
            self.engine.attach('c2', SOLVED_FACELETS_3x3x3), [],
        )

    def test_cube_gone_at_the_go(self) -> None:
        """An inspection the cube left is a bug, which is told."""
        self.inspect()
        self.engine.cube = None
        with self.assertRaisesRegex(RuntimeError, 'without a cube'):
            self.engine.go()


class TestGo(MatchTestCase):
    """The date the time runs from."""

    def test_reaction_included(self) -> None:
        """The time counts from the GO, not from the first move."""
        self.start()
        events = self.turn(SOLUTION, AT + SECOND)
        self.assertEqual(self.outcome.cause, Cause.SOLVED)
        self.assertEqual(self.outcome.time, SECOND + 300 * MS)
        self.assertEqual(self.outcome.at, AT)
        self.assertEqual(
            topics(events)[-3:], ['stop', 'session.result', 'init'],
        )

    def test_result_without_moves(self) -> None:
        """Nobody sees the moves before everyone is done."""
        self.start()
        events = self.turn(SOLUTION, AT)
        results = [
            event.data for event in events
            if event.topic == 'session.result'
        ]
        self.assertEqual(results, [{
            'counter': 1, 'time': 300 * MS, 'flag': '', 'saved': False,
        }])

    def test_move_on_its_way(self) -> None:
        """A move dated before the GO, heard after, gains nothing."""
        self.start()
        self.turn(SOLUTION, AT - 50 * MS)
        self.assertEqual(self.outcome.time, 250 * MS)
        self.assertEqual(len(self.outcome.moves), 4)

    def test_heard_before_the_go(self) -> None:
        """A move dated after the GO is one, a hair ahead or not."""
        for ahead, state in (
                (GO_TOLERANCE, 'solving'), (GO_TOLERANCE + 1, 'scrambling'),
        ):
            with self.subTest(ahead=ahead):
                self.setUp()
                self.inspect()
                self.engine.move('U', AT, arrival=GO - ahead)
                self.assertEqual(self.engine.state, state)

    def test_all_before_the_go(self) -> None:
        """A solve that took no time is worth nothing."""
        self.start()
        self.turn(SOLUTION, AT - 10 * SECOND)
        self.assertEqual(self.outcome.time, 0)
        self.assertEqual(self.outcome.worth, 0)


class TestEnds(MatchTestCase):
    """How a match ends for a player."""

    def test_stop(self) -> None:
        """A key gives a DNF, dated by the last move."""
        self.start()
        self.turn('U R', AT + SECOND)
        self.engine.rotation('x', AT + 2 * SECOND)
        self.engine.stop('c1', AT + 9 * SECOND)
        self.assertEqual(self.outcome.cause, Cause.STOPPED)
        self.assertEqual(self.outcome.flag, 'DNF')
        self.assertEqual(self.outcome.time, SECOND + 100 * MS)
        self.assertEqual(self.outcome.worth, 0)

    def test_stop_too_early(self) -> None:
        """There is nothing to stop before a first move."""
        with self.assertRaises(WrongStateError):
            self.engine.stop('c1', AT)
        self.start()
        with self.assertRaises(WrongStateError):
            self.engine.stop('c1', AT + SECOND)
        self.assertEqual(self.engine.state, 'solving')

    def test_lost(self) -> None:
        """Losing the cube after the GO is a DNF, and no cancellation."""
        for lose in (self.engine.lose_source, self.engine.detach):
            with self.subTest(lose=lose.__name__):
                self.start()
                self.turn('U', AT + SECOND)
                events = lose()
                self.assertEqual(
                    topics(events), ['stop', 'session.result', 'init'],
                )
                self.assertEqual(self.outcome.cause, Cause.LOST)
                self.assertEqual(self.outcome.time, 0)
                self.assertEqual(len(self.outcome.moves), 1)
                self.engine.attach('c1', SOLVED_FACELETS_3x3x3)

    def test_too_long(self) -> None:
        """A solve cut short has no time, and keeps its moves."""
        self.start()
        self.turn('U', AT + SECOND)
        self.engine.fail(Cause.TOO_LONG)
        self.assertEqual(self.outcome.cause, Cause.TOO_LONG)
        self.assertEqual(self.outcome.time, 0)
        self.assertEqual(self.engine.state, 'init')
        self.assertEqual(self.turn('R'), [])

    def test_starting_hold(self) -> None:
        """The moves open with the hold, the observation left out."""
        self.start()
        self.engine.rotation('y', AT + MS)
        self.engine.rotation('x', AT + 2 * MS)
        self.engine.rotation("x'", AT + 3 * MS)
        self.turn('U R', AT + SECOND)
        self.engine.rotation('x', AT + SECOND + 50 * MS)
        self.engine.fail(Cause.LOST)

        self.assertEqual(
            [entry.move for entry in self.outcome.moves],
            ['y', 'U', 'x', 'R'],
        )

    def test_moves_published(self) -> None:
        """Anybody may check the result again from what is published."""
        self.start()
        self.engine.move(
            'U', AT + SECOND, serial=255, cube_timestamp=12,
        )
        self.engine.rotation('y', AT + SECOND + 1)
        self.engine.move('R', AT + 2 * SECOND, serial=0, history=True)
        self.turn("U' R'", AT + 3 * SECOND)

        solve = self.outcome.as_solve
        self.assertEqual(solve['at'], AT)
        self.assertEqual(solve['moves'][0], {
            'move': 'U', 'clock': AT + SECOND, 'cube_timestamp': 12,
            'serial': 255, 'history': False,
        })
        self.assertTrue(solve['moves'][2]['history'])

        cube = VCube(solve['facelets'])
        self.assertFalse(cube.is_solved)
        for move in solve['moves']:
            if move['move'] != 'y':
                cube.rotate(move['move'])
        self.assertTrue(cube.is_solved)
        self.assertEqual(
            solve['moves'][-1]['clock'] - solve['at'], self.outcome.time,
        )

    def test_impossible(self) -> None:
        """What no cube can show is refused, and not ranked."""
        self.start()
        for rank, (move, serial) in enumerate(zip(
                SOLUTION.split(), (1, 2, 4, 5), strict=True,
        )):
            self.engine.move(move, AT + rank * SECOND, serial=serial)
        self.assertEqual(self.outcome.cause, Cause.SOLVED)
        self.assertEqual(self.outcome.verdict, 'refused')
        self.assertEqual(self.outcome.reasons, (Reason.SERIAL_GAP,))
        self.assertEqual(self.outcome.worth, 0)

    def test_recovered_move(self) -> None:
        """A move told after the fact is dated then, and no lie."""
        self.start()
        for move, clock, serial, history in (
                ('U', 1, 1, False), ('R', 4, 2, True),
                ("U'", 2, 3, False), ("R'", 5, 4, False),
        ):
            self.engine.move(
                move, AT + clock * SECOND, serial=serial, history=history,
            )
        self.assertEqual(self.outcome.cause, Cause.SOLVED)
        self.assertEqual(self.outcome.reasons, ())
        self.assertEqual(self.outcome.time, 5 * SECOND)

    def test_next_match(self) -> None:
        """A match starts afresh, whatever the state of the cube."""
        self.start()
        self.turn('U', AT + SECOND)
        self.engine.fail(Cause.TOO_LONG)

        events = self.engine.play(parse_moves('F D L'), 2)
        self.assertIsNone(self.engine.outcome)
        self.turn(events[0].data['oriented'])
        self.assertEqual(self.engine.state, 'scrambled')


class TestCommands(MatchTestCase):
    """What a player may ask for."""

    def test_refused(self) -> None:
        """The commands of an attempt alone are refused in any state."""
        commands: tuple[Callable[[], list[Event]], ...] = (
            lambda: self.engine.scrambled(0),
            self.engine.skip,
            lambda: self.engine.start('c1', 0),
            lambda: self.engine.settle('save'),
        )
        for advance in (list, self.inspect, self.engine.go):
            advance()
            state = self.engine.state
            for command in commands:
                with self.assertRaises(NotAllowedError):
                    command()
            self.assertEqual(self.engine.state, state)

    def test_accepts(self) -> None:
        """Only the stop is offered, once the time runs."""
        self.assertEqual(self.engine.accepts, {})
        self.inspect()
        self.assertEqual(self.engine.accepts, {})
        self.engine.go()
        self.assertEqual(self.engine.accepts, {'attempt.stop': []})

    def test_close(self) -> None:
        """A session ends without cancelling anything."""
        self.start()
        self.assertEqual(topics(self.engine.close()), ['session.end'])
