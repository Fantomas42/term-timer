"""
Tests for the state machine of a session.

The table of the protocol is tested cell by cell: every input, in every
lasting state, refusals included.
"""
import unittest
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from typing import Final

from cubing_algs.algorithm import Algorithm
from cubing_algs.parsing import parse_moves
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.vcube import VCube

from term_timer.engine.events import Draw
from term_timer.engine.events import End
from term_timer.engine.events import EngineError
from term_timer.engine.events import Event
from term_timer.engine.events import Keep
from term_timer.engine.events import Result
from term_timer.engine.events import Settle
from term_timer.engine.session import SessionEngine
from term_timer.engine.session import SessionOptions

MS: Final = 1_000_000

PILOT: Final = 'c1'
SOURCE: Final = 'c1'
OTHER: Final = 'c2'

SCRAMBLES: Final = ("R U R' U'", 'F D L', 'B U2 R', 'L2 F R')

UNSOLVABLE: Final = 'UUUUUUUUF' + SOLVED_FACELETS_3x3x3[9:18] + (
    'FFRFFFFFF' + SOLVED_FACELETS_3x3x3[27:]
)

LASTING: Final = (
    'init', 'scrambling', 'scrambled', 'inspecting', 'solving', 'saving',
)

Input = Callable[[SessionEngine], list[Event]]


class MemoryHost:
    """A host answering the demands of an engine from memory."""

    def __init__(
            self,
            options: SessionOptions | None = None,
            scrambles: tuple[str, ...] = SCRAMBLES,
    ) -> None:
        """
        Host a session, not opened yet.

        Args:
            options: Options of the session.
            scrambles: Scrambles drawn, one after the other.

        """
        self.engine = SessionEngine(options or SessionOptions())
        self.scrambles = [parse_moves(moves) for moves in scrambles]
        self.events: list[Event] = []
        self.kept: list[Result] = []
        self.settled: list[Settle] = []
        self.clock = 0

    def play(self, events: list[Event]) -> list[Event]:
        """
        Take the events of an input, and answer what it demands.

        Returns:
            Every event of the input, up to the next one.

        """
        played = list(events)

        while (demand := self.engine.demand) is not None:
            if isinstance(demand, Draw):
                played += self.engine.prepare(self.draw())
            elif isinstance(demand, Keep):
                self.kept.append(demand.result)
                played += self.engine.kept(
                    [Event('session.stats', {})], saved=True,
                )
            else:
                self.settled.append(demand)
                played += self.engine.settled(
                    [] if demand.withdrawn
                    else [Event('session.solve', {})],
                )

        self.events += played

        return played

    def draw(self) -> Algorithm | None:
        """
        Draw the next scramble.

        Returns:
            The scramble, None once they are all drawn.

        """
        return self.scrambles.pop(0) if self.scrambles else None

    def turn(self, moves: str, step: int = 100 * MS) -> list[Event]:
        """
        Turn the cube, one move after the other.

        Returns:
            Every event the moves caused.

        """
        played = []
        for move in moves.split():
            self.clock += step
            played += self.play(self.engine.move(move, self.clock))

        return played


@dataclass(frozen=True)
class Outcome:
    """What an input changed, reduced to what the table says."""

    state: str = ''
    events: tuple[str, ...] = ()
    error: str = ''
    cancel: str = ''


def build(state: str, *, cubed: bool, retry: bool = True) -> MemoryHost:
    """
    Bring a session to a state.

    Returns:
        The host of the session, in that state.

    Raises:
        AssertionError: The session went somewhere else.

    """
    host = MemoryHost(SessionOptions(
        countdown=15 if state == 'inspecting' else 0,
        orientation='DF',
        retry=retry,
    ))
    engine = host.engine

    host.play(engine.open())
    if cubed:
        host.play(engine.attach(SOURCE, SOLVED_FACELETS_3x3x3, 'GAN'))

    if state == 'init':
        # The only lasting reason to be there
        host.play(engine.attach(SOURCE, SOLVED_FACELETS_3x3x3, 'GAN')
                  if not cubed else [])
        host.play(engine.lose_source())
    if state in {'scrambled', 'inspecting', 'solving', 'saving'}:
        if cubed:
            host.turn("R U R' U'")
        else:
            host.play(engine.scrambled(1000 * MS))
    if state in {'solving', 'saving'}:
        if cubed:
            host.turn('U')
        else:
            host.play(engine.start(PILOT, 2000 * MS))
    if state == 'saving':
        if cubed:
            host.turn("R U' R'")
        else:
            host.play(engine.stop(PILOT, 5000 * MS))

    if engine.state != state:
        msg = f'Built { engine.state }, not { state }'
        raise AssertionError(msg)

    host.events.clear()

    return host


def outcome(host: MemoryHost, given: Input) -> Outcome:
    """
    Give an input to a session.

    Returns:
        What it changed.

    """
    try:
        events = host.play(given(host.engine))
    except EngineError as error:
        return Outcome(host.engine.state, error=error.code)

    return Outcome(
        'ended' if host.engine.ended else host.engine.state,
        tuple(
            str(event.data['state']) if event.topic == 'session.state'
            else event.topic
            for event in events
        ),
        cancel=next(
            (
                str(event.data['reason']) for event in events
                if event.topic == 'session.cancel'
            ),
            '',
        ),
    )


def move(engine: SessionEngine) -> list[Event]:
    """
    Turn a face, deciding of nothing.

    Returns:
        The events of the move.

    """
    return engine.move('U', 9000 * MS)


def rotation(engine: SessionEngine) -> list[Event]:
    """
    Turn the whole cube.

    Returns:
        The events of the rotation.

    """
    return engine.rotation('y', 9000 * MS)


def start(engine: SessionEngine) -> list[Event]:
    """
    Press the key starting the solve.

    Returns:
        The events of the start.

    """
    return engine.start(PILOT, 9000 * MS)


def stop(engine: SessionEngine) -> list[Event]:
    """
    Press the key stopping the solve.

    Returns:
        The events of the stop.

    """
    return engine.stop(PILOT, 9000 * MS)


def attach(engine: SessionEngine) -> list[Event]:
    """
    Connect a cube.

    Returns:
        The events of the arrival.

    """
    return engine.attach(OTHER, SOLVED_FACELETS_3x3x3, 'GAN')


SCRAMBLE = 'session.scramble'
PROGRESS = 'session.progress'
CANCEL = 'session.cancel'
RESULT = 'session.result'
STATS = 'session.stats'
SOLVE = 'session.solve'
END = 'session.end'

NEW_ATTEMPT = ('init', SCRAMBLE, 'scrambling')


class TableTestCase(unittest.TestCase):
    """The transitions of the protocol, one row per test."""

    def check_row(
            self,
            given: Input,
            row: dict[str, Outcome],
            *,
            cubed: bool,
    ) -> None:
        """Give an input to a session in every state, and compare."""
        self.assertEqual(tuple(row), LASTING)

        for state, expected in row.items():
            with self.subTest(state=state, cubed=cubed):
                host = build(state, cubed=cubed)
                counter = host.engine.counter

                self.assertEqual(outcome(host, given), expected)

                if expected.error:
                    self.assertEqual(host.events, [])
                    self.assertEqual(host.engine.counter, counter)

    def check_only(
            self,
            given: Input,
            taken: dict[str, Outcome],
            *,
            cubed: bool,
            error: str = 'wrong_state',
    ) -> None:
        """Compare an input refused by every other state."""
        self.check_row(
            given,
            {
                state: taken.get(state, Outcome(state, error=error))
                for state in LASTING
            },
            cubed=cubed,
        )

    def test_move(self) -> None:
        """A move scrambles, starts, solves, and is otherwise followed."""
        self.check_row(
            move,
            {
                'init': Outcome('init'),
                'scrambling': Outcome('scrambling', (PROGRESS,)),
                'scrambled': Outcome('solving', ('solving',)),
                'inspecting': Outcome('solving', ('inspected', 'solving')),
                'solving': Outcome('solving'),
                'saving': Outcome('saving'),
            },
            cubed=True,
        )

    def test_move_reaching_the_scramble(self) -> None:
        """The state of the cube is what ends the scrambling."""
        host = build('scrambling', cubed=True)
        host.turn("R U R'")

        self.assertEqual(
            outcome(host, lambda engine: engine.move("U'", 5 * MS)),
            Outcome('scrambled', (PROGRESS, 'scrambled')),
        )

    def test_move_solving_the_cube(self) -> None:
        """The state of the cube is what ends the solve."""
        host = build('solving', cubed=True)
        host.turn("R U'")

        self.assertEqual(
            outcome(host, lambda engine: engine.move("R'", 5000 * MS)),
            Outcome('saving', (
                *(['session.step'] * 7), 'stop', RESULT, STATS, 'saving',
            )),
        )

    def test_gesture(self) -> None:
        """Two moves undoing each other settle the attempt."""
        for moves, expected in (
                ("U U'", Outcome('scrambling', (SOLVE, *NEW_ATTEMPT))),
                # The cube is held in DF: its U is the D of the solver
                ("D D'", Outcome('scrambling', (SOLVE, *NEW_ATTEMPT))),
        ):
            host = build('saving', cubed=True)
            first, last = moves.split()
            host.turn(first)
            closing = first == 'U'

            with self.subTest(moves=moves):
                result = outcome(
                    host, lambda engine, last=last: engine.move(  # type: ignore[misc]
                        last, 9000 * MS,
                    ),
                )
                self.assertEqual(
                    result,
                    Outcome('ended', (SOLVE, END)) if closing else expected,
                )

    def test_rotation(self) -> None:
        """A rotation is followed everywhere, and decides of nothing."""
        self.check_row(
            rotation,
            {
                state: Outcome(state) for state in LASTING
            },
            cubed=True,
        )

        host = build('scrambling', cubed=True)
        host.turn('R')

        self.assertEqual(
            outcome(host, rotation), Outcome('scrambling', (PROGRESS,)),
        )

    def test_rotation_is_recorded(self) -> None:
        """The reconstruction of the solve needs the rotations."""
        host = build('solving', cubed=True)
        host.play(host.engine.rotation('y', host.clock + MS))
        host.play(host.engine.stop(PILOT, host.clock + 2 * MS))

        self.assertEqual(host.kept[0].timed_moves, 'U@0 y@1')

    def test_scrambled(self) -> None:
        """Only a solver without a cube says the cube is scrambled."""
        def scrambled(engine: SessionEngine) -> list[Event]:
            return engine.scrambled(9000 * MS)

        self.check_only(
            scrambled,
            {'scrambling': Outcome('scrambled', ('scrambled',))},
            cubed=False,
        )
        self.check_only(
            scrambled,
            {'scrambling': Outcome('scrambling', error='not_allowed')},
            cubed=True,
        )

    def test_skip(self) -> None:
        """A scramble is given up before being applied, never after."""
        for cubed in (True, False):
            self.check_only(
                lambda engine: engine.skip(),
                {
                    'scrambling': Outcome(
                        'scrambling', (CANCEL, *NEW_ATTEMPT),
                        cancel='skipped',
                    ),
                },
                cubed=cubed,
            )

    def test_start(self) -> None:
        """A key starts what is ready, with or without a cube."""
        for cubed in (True, False):
            self.check_only(
                start,
                {
                    'scrambled': Outcome('solving', ('solving',)),
                    'inspecting': Outcome(
                        'solving', ('inspected', 'solving'),
                    ),
                },
                cubed=cubed,
            )

    def test_stop(self) -> None:
        """A key stops what runs, with or without a cube."""
        for cubed in (True, False):
            self.check_only(
                stop,
                {
                    'solving': Outcome(
                        'saving', ('stop', RESULT, STATS, 'saving'),
                    ),
                },
                cubed=cubed,
            )

    def test_stop_without_any_move(self) -> None:
        """A key started and stopped a cube nobody touched."""
        host = build('scrambled', cubed=True)
        host.play(start(host.engine))
        host.play(rotation(host.engine))

        self.assertEqual(
            outcome(host, stop),
            Outcome(
                'scrambling', (CANCEL, *NEW_ATTEMPT), cancel='misfire',
            ),
        )
        self.assertEqual(host.kept, [])

    def test_settle(self) -> None:
        """A decision is only taken on a pending attempt."""
        for cubed in (True, False):
            self.check_only(
                lambda engine: engine.settle('save'),
                {
                    'saving': Outcome('scrambling', (SOLVE, *NEW_ATTEMPT)),
                },
                cubed=cubed,
            )

    def test_attach(self) -> None:
        """
        A cube takes the attempt still being scrambled.

        A cube always comes after the session is opened, hence after its
        first scramble: waiting for the next attempt would make the
        first one manual, always.
        """
        self.check_row(
            attach,
            {
                'init': Outcome('scrambling', (SCRAMBLE, 'scrambling')),
                'scrambling': Outcome(
                    'scrambling', (SCRAMBLE, 'scrambling'),
                ),
                'scrambled': Outcome('scrambled'),
                'inspecting': Outcome('inspecting'),
                'solving': Outcome('solving'),
                'saving': Outcome('saving'),
            },
            cubed=False,
        )

    def test_attach_twice(self) -> None:
        """There is one source at most."""
        for state in LASTING[1:]:
            with self.subTest(state=state):
                self.assertEqual(
                    outcome(build(state, cubed=True), attach),
                    Outcome(state, error='source_taken'),
                )

    def test_detach(self) -> None:
        """Without its cube, an attempt goes on by hand when it can."""
        self.check_row(
            lambda engine: engine.detach(),
            {
                'init': Outcome('scrambling', (SCRAMBLE, 'scrambling')),
                'scrambling': Outcome(
                    'scrambling', (SCRAMBLE, 'scrambling'),
                ),
                'scrambled': Outcome('scrambled'),
                'inspecting': Outcome('inspecting'),
                'solving': Outcome(
                    'scrambling', (CANCEL, *NEW_ATTEMPT),
                    cancel='source_lost',
                ),
                'saving': Outcome('saving'),
            },
            cubed=True,
        )

    def test_detach_nothing(self) -> None:
        """A session on the keyboard has no source to let go."""
        for state in LASTING[1:]:
            with self.subTest(state=state):
                self.assertEqual(
                    outcome(
                        build(state, cubed=False),
                        lambda engine: engine.detach(),
                    ),
                    Outcome(state, error='wrong_state'),
                )

    def test_source_lost(self) -> None:
        """A lost cube is waited for, and cancels what it was timing."""
        self.check_row(
            lambda engine: engine.lose_source(),
            {
                'init': Outcome('init'),
                'scrambling': Outcome('init', ('init',)),
                'scrambled': Outcome('init', ('init',)),
                'inspecting': Outcome('init', ('init',)),
                'solving': Outcome(
                    'init', (CANCEL, 'init'), cancel='source_lost',
                ),
                'saving': Outcome('saving'),
            },
            cubed=True,
        )

    def test_close(self) -> None:
        """A running attempt is lost, a pending one is kept."""
        for cubed in (True, False):
            self.check_row(
                lambda engine: engine.close(),
                {
                    'init': Outcome('ended', (END,)),
                    'scrambling': Outcome('ended', (END,)),
                    'scrambled': Outcome('ended', (END,)),
                    'inspecting': Outcome('ended', (END,)),
                    'solving': Outcome(
                        'ended', (CANCEL, END), cancel='closed',
                    ),
                    'saving': Outcome('ended', (SOLVE, END)),
                },
                cubed=cubed,
            )


class TestAccepts(unittest.TestCase):
    """What the state says it takes is what it takes."""

    def commands(self, *, cubed: bool) -> dict[str, dict[str, Any]]:
        """
        Read what every state accepts.

        Returns:
            The commands announced, by state.

        """
        accepted = {}
        for state in LASTING:
            accepted[state] = build(state, cubed=cubed).engine.accepts
            self.assertEqual(accepted[state].pop('session.close'), [])

        return accepted

    def test_cube(self) -> None:
        """A cube says when it is scrambled, and carries its flag."""
        self.assertEqual(self.commands(cubed=True), {
            'init': {},
            'scrambling': {'attempt.skip': []},
            'scrambled': {'attempt.start': []},
            'inspecting': {'attempt.start': []},
            'solving': {'attempt.stop': []},
            'saving': {'attempt.settle': ['save', 'discard', 'retry']},
        })

    def test_manual(self) -> None:
        """Nothing can be checked on the keyboard: the flag is given."""
        self.assertEqual(self.commands(cubed=False), {
            'init': {},
            'scrambling': {'attempt.scrambled': [], 'attempt.skip': []},
            'scrambled': {'attempt.start': []},
            'inspecting': {'attempt.start': []},
            'solving': {'attempt.stop': []},
            'saving': {
                'attempt.settle': [
                    'save', 'dnf', 'plus_two', 'discard', 'retry',
                ],
            },
        })

    def test_imposed_scramble(self) -> None:
        """A retry is not offered where a discard does the same."""
        host = build('saving', cubed=True, retry=False)

        self.assertEqual(
            host.engine.accepts['attempt.settle'], ['save', 'discard'],
        )
        self.assertEqual(
            outcome(host, lambda engine: engine.settle('retry')),
            Outcome('saving', error='not_allowed'),
        )


class TestSettling(unittest.TestCase):
    """Decisions, their flags and what follows them."""

    @staticmethod
    def settle(
            verdict: str, then: str = 'next', *, cubed: bool = False,
    ) -> tuple[MemoryHost, Outcome]:
        """
        Settle a pending attempt.

        Returns:
            The host, and what the decision changed.

        """
        host = build('saving', cubed=cubed)

        return host, outcome(
            host, lambda engine: engine.settle(verdict, then),
        )

    def test_flags(self) -> None:
        """A flag corrects the attempt, and counts it."""
        for verdict, flag in (('save', ''), ('dnf', 'DNF'),
                              ('plus_two', '+2')):
            host, result = self.settle(verdict)

            with self.subTest(verdict=verdict):
                self.assertEqual(
                    result, Outcome('scrambling', (SOLVE, *NEW_ATTEMPT)),
                )
                self.assertEqual(host.settled[0].result.flag, flag)
                self.assertFalse(host.settled[0].withdrawn)
                self.assertEqual(host.engine.counter, 2)

    def test_withdrawn(self) -> None:
        """A discard draws another scramble, a retry the same one."""
        for verdict, reason, scramble in (
                ('discard', 'discarded', SCRAMBLES[1]),
                ('retry', 'retried', SCRAMBLES[0]),
        ):
            host, result = self.settle(verdict, cubed=True)

            with self.subTest(verdict=verdict):
                self.assertEqual(
                    result,
                    Outcome(
                        'scrambling', (CANCEL, *NEW_ATTEMPT), cancel=reason,
                    ),
                )
                self.assertTrue(host.settled[0].withdrawn)
                self.assertEqual(host.engine.counter, 1)
                self.assertEqual(
                    str(host.engine.current.scramble), scramble,
                )

    def test_close(self) -> None:
        """Every decision may be the last one."""
        for verdict, events in (
                ('save', (SOLVE, END)), ('discard', (CANCEL, END)),
        ):
            _, result = self.settle(verdict, 'close')

            with self.subTest(verdict=verdict):
                self.assertEqual(result.state, 'ended')
                self.assertEqual(result.events, events)

    def test_refused(self) -> None:
        """A decision unknown or not offered leaves the attempt alone."""
        for verdict, then, cubed, error in (
                ('dnf', 'next', True, 'not_allowed'),
                ('plus_two', 'next', True, 'not_allowed'),
                ('burn', 'next', False, 'bad_request'),
                ('save', 'later', False, 'bad_request'),
        ):
            with self.subTest(verdict=verdict, then=then):
                host, result = self.settle(verdict, then, cubed=cubed)

                self.assertEqual(result, Outcome('saving', error=error))
                self.assertEqual(host.settled, [])

    def test_nothing_written(self) -> None:
        """The attempt stays pending when the decision is not written."""
        host = build('saving', cubed=False)
        host.engine.settle('dnf')
        host.engine.unsettled()

        self.assertEqual(host.engine.state, 'saving')
        self.assertEqual(
            outcome(host, lambda engine: engine.settle('save')).state,
            'scrambling',
        )
        self.assertEqual(host.settled[0].result.flag, '')

    def test_free_play(self) -> None:
        """Nothing is decided in free play."""
        host = MemoryHost(SessionOptions(free_play=True))
        host.play(host.engine.open())
        host.play(host.engine.scrambled(0))
        host.play(host.engine.start(PILOT, 0))

        self.assertEqual(
            outcome(host, stop),
            Outcome(
                'scrambling', ('stop', RESULT, STATS, *NEW_ATTEMPT),
            ),
        )
        self.assertEqual(host.engine.counter, 2)

    def test_no_rating(self) -> None:
        """A rating is refused where none is offered."""
        host = build('saving', cubed=True)
        self.assertEqual(
            outcome(
                host, lambda engine: engine.settle('save', 'next', rating=3),
            ).error, 'not_allowed',
        )

    def test_nothing_under_way(self) -> None:
        """What the engine cannot do without is told missing."""
        engine = SessionEngine(SessionOptions())
        with self.assertRaisesRegex(RuntimeError, 'No decision is'):
            engine.settled([])
        with self.assertRaisesRegex(RuntimeError, 'No attempt in state'):
            engine.current  # ruff: ignore[useless-expression]
        host = build('solving', cubed=True)
        with self.assertRaisesRegex(RuntimeError, 'No result in state'):
            host.engine.result  # ruff: ignore[useless-expression]

    def test_nothing_to_read(self) -> None:
        """A move is lost on an attempt without a scramble nor gestures."""
        engine = build('saving', cubed=True).engine
        engine.current.gestures = None
        engine.current.progress = None
        self.assertEqual(engine.move('R', 1), [])
        self.assertEqual(engine.follow_scramble('R', 1), [])
        self.assertEqual(engine.state, 'saving')


class TestClocks(unittest.TestCase):
    """Both dates of a duration come from the same clock."""

    def test_inspection_keeps_the_first_move(self) -> None:
        """
        The move ending an inspection is the first of the solve.

        Version 1 loses it, and the reconstruction no longer solves.
        """
        host = build('inspecting', cubed=True)
        host.turn("U R U' R'")
        result = host.kept[0]

        self.assertEqual(result.timed_moves, "U@0 R@100 U'@200 R'@300")
        self.assertEqual(result.time, 300 * MS)
        self.assertEqual(result.flag, '')

    def test_manual(self) -> None:
        """Two keys of one client make a time."""
        host = build('solving', cubed=False)
        host.play(host.engine.stop(PILOT, 4500 * MS))

        self.assertEqual(host.kept[0].time, 2500 * MS)
        self.assertEqual(host.kept[0].flag, '')
        self.assertEqual(host.kept[0].device, '')

    def test_manual_stopped_by_another_client(self) -> None:
        """Two keys of two clients make nothing."""
        host = build('solving', cubed=False)

        self.assertEqual(
            outcome(host, lambda engine: engine.stop(OTHER, 9 * MS)),
            Outcome(
                'scrambling', (CANCEL, *NEW_ATTEMPT), cancel='pilot_lost',
            ),
        )
        self.assertEqual(host.engine.attempts, 0)

    def test_key_of_the_source(self) -> None:
        """A client holding both dates the start and the stop itself."""
        host = build('scrambled', cubed=True)
        key = host.clock + 50 * MS
        host.play(host.engine.start(SOURCE, key))
        host.turn('U R')
        host.play(host.engine.stop(SOURCE, host.clock + 30 * MS))

        self.assertEqual(host.kept[0].time, host.clock + 30 * MS - key)
        self.assertEqual(host.kept[0].flag, 'DNF')

    def test_key_of_another_client(self) -> None:
        """The dates of the source win over the ones of the pilot."""
        host = build('scrambled', cubed=True)
        host.play(host.engine.start(OTHER, 1))
        host.play(host.engine.rotation('y', host.clock + MS))
        host.turn('U R L')
        host.play(host.engine.stop(OTHER, 2))

        self.assertEqual(host.kept[0].time, 200 * MS)
        self.assertEqual(host.kept[0].flag, 'DNF')

    def test_key_of_another_client_solved_by_the_cube(self) -> None:
        """Started by a foreign key, the cube still stops by itself."""
        host = build('scrambled', cubed=True)
        host.play(host.engine.start(OTHER, 10 ** 18))
        host.turn("U R U' R'")

        self.assertEqual(host.kept[0].time, 300 * MS)
        self.assertEqual(host.kept[0].flag, '')

    def test_clock_backwards(self) -> None:
        """A broken clock is noted, and never makes a negative time."""
        host = build('solving', cubed=True)
        host.play(host.engine.stop(SOURCE, 0))
        self.assertEqual(host.kept[0].time, 0)

        host = build('solving', cubed=True)
        host.play(host.engine.move('R', 1))
        host.play(stop(host.engine))
        self.assertEqual(host.kept[0].reasons, ('clock_backwards',))


class TestSource(unittest.TestCase):
    """The cube comes, goes, and comes back."""

    def test_back_with_the_same_scramble(self) -> None:
        """A cube lost before the start finds its scramble again."""
        host = build('scrambling', cubed=True)
        host.turn('R')
        cube = VCube(size=3)
        cube.rotate('R')
        host.play(host.engine.lose_source())
        host.play(host.engine.attach(OTHER, cube.state))

        scramble = host.events[-2]
        self.assertEqual(scramble.topic, SCRAMBLE)
        self.assertEqual(scramble.data['scramble'], SCRAMBLES[0])
        # The path is the one left from the state the cube is in
        self.assertNotEqual(scramble.data['oriented'], "L D L' D'")

        host.turn("U R' U'")
        self.assertEqual(host.engine.state, 'scrambled')

    def test_back_already_scrambled(self) -> None:
        """Nothing is left to turn on a cube scrambled already."""
        host = build('scrambled', cubed=True)
        cube = VCube(size=3)
        cube.rotate(SCRAMBLES[0])
        host.play(host.engine.lose_source())

        self.assertEqual(
            outcome(
                host, lambda engine: engine.attach(OTHER, cube.state),
            ),
            Outcome('scrambled', (
                SCRAMBLE, 'scrambling', PROGRESS, 'scrambled',
            )),
        )

    def test_back_after_a_lost_solve(self) -> None:
        """A scramble seen solving is never given twice."""
        host = build('solving', cubed=True)
        host.play(host.engine.lose_source())
        self.assertEqual(host.engine.attempts, 0)

        host.play(attach(host.engine))
        self.assertEqual(str(host.engine.current.scramble), SCRAMBLES[1])

    def test_lost_in_front_of_the_decision(self) -> None:
        """The decision stands, and the next attempt waits."""
        host = build('saving', cubed=True)
        host.play(host.engine.lose_source())

        self.assertEqual(
            outcome(host, lambda engine: engine.settle('save')),
            Outcome('init', (SOLVE, 'init')),
        )
        self.assertIsNone(host.engine.demand)

    def test_detached_in_front_of_the_start(self) -> None:
        """An attempt whose cube is gone is timed by hand."""
        host = build('scrambled', cubed=True)
        host.play(host.engine.detach())
        host.play(host.engine.start(PILOT, 0))
        host.play(host.engine.stop(PILOT, 700))

        self.assertEqual(host.kept[0].time, 700)
        self.assertEqual(host.kept[0].flag, '')
        self.assertIn('dnf', host.engine.verdicts)

    def test_attached_during_a_manual_solve(self) -> None:
        """A cube arriving in the middle is followed, and times nothing."""
        host = build('solving', cubed=False)
        host.play(attach(host.engine))
        host.turn("U U'")

        self.assertEqual(host.engine.state, 'solving')
        host.play(host.engine.stop(PILOT, 5000 * MS))
        host.turn("U U'")
        self.assertEqual(host.engine.state, 'saving')
        self.assertEqual(host.kept[0].moves, ())

        host.play(host.engine.settle('save'))
        self.assertTrue(host.engine.current.cubed)

    def test_cube_nobody_can_scramble(self) -> None:
        """A twisted corner or a broken state is refused at the door."""
        for facelets in ('', 'U' * 54, UNSOLVABLE):
            host = build('scrambling', cubed=False)

            with self.subTest(facelets=facelets):
                self.assertEqual(
                    outcome(
                        host,
                        lambda engine, facelets=facelets: engine.attach(  # type: ignore[misc]
                            SOURCE, facelets,
                        ),
                    ),
                    Outcome('scrambling', error='bad_request'),
                )
                self.assertIsNone(host.engine.cube)

    def test_cube_of_another_size(self) -> None:
        """Connected cubes are 3x3x3."""
        host = MemoryHost(SessionOptions(cube_size=4), ('Rw U',))
        host.play(host.engine.open())

        self.assertEqual(
            outcome(host, attach),
            Outcome('scrambling', error='not_allowed'),
        )

    def test_scramble_from_the_state_of_the_cube(self) -> None:
        """A cube left unsolved is led to the next scramble."""
        host = build('solving', cubed=True)
        host.play(host.engine.rotation('y', host.clock))
        host.turn('R L')
        host.play(host.engine.stop(SOURCE, host.clock))
        host.play(host.engine.settle('save'))

        scramble = host.events[-2].data
        self.assertEqual(scramble['scramble'], SCRAMBLES[1])

        # Held in DF, so that translating twice gives the cube frame back
        host.turn(str(host.engine.reorient(
            parse_moves(scramble['oriented']),
        )))
        self.assertEqual(host.engine.state, 'scrambled')


class TestSession(unittest.TestCase):
    """The session around its attempts."""

    def test_opening(self) -> None:
        """A session goes straight to its first scramble."""
        host = MemoryHost(SessionOptions(orientation='DF', total=4))
        host.play(host.engine.open())

        self.assertEqual(
            [event.topic for event in host.events],
            ['session.state', 'session.state', SCRAMBLE, 'session.state'],
        )
        self.assertEqual(host.events[2].data, {
            'scramble': "R U R' U'",
            'oriented': "L D L' D'",
            'rotation': 'z2',
            'facelets': VCube(size=3).rotate("R U R' U'"),
            'cube_size': 3,
            'index': 1,
            'total': 4,
        })
        self.assertEqual(host.events[3].data, {
            'state': 'scrambling',
            'previous': 'init',
            'counter': 1,
            'accepts': {
                'attempt.scrambled': [],
                'attempt.skip': [],
                'session.close': [],
            },
        })

    def test_dates_and_countdown(self) -> None:
        """A state carries the date of its cause, and its countdown."""
        host = MemoryHost(SessionOptions(countdown=15))
        host.play(host.engine.open())
        scrambled, inspecting = host.play(host.engine.scrambled(12))

        self.assertEqual(scrambled.data['at'], 12)
        self.assertNotIn('countdown', scrambled.data)
        self.assertEqual(inspecting.data['countdown'], 15)

    def test_no_scramble_left(self) -> None:
        """A list of scrambles ends the session with it."""
        host = MemoryHost(scrambles=('R', 'U'))
        host.play(host.engine.open())
        host.play(host.engine.skip())
        host.play(host.engine.skip())

        self.assertEqual(host.engine.ended, 'completed')
        self.assertEqual(host.events[-1], (END, {'reason': 'completed'}))

    def test_count_of_attempts(self) -> None:
        """Every attempt counts but the ones done again."""
        host = MemoryHost(SessionOptions(solves=3))
        engine = host.engine
        host.play(engine.open())

        def attempt(verdict: str) -> None:
            host.play(engine.scrambled(0))
            host.play(engine.start(PILOT, 0))
            host.play(engine.stop(PILOT, 5))
            host.play(engine.settle(verdict))

        attempt('retry')
        attempt('save')
        attempt('discard')
        self.assertEqual(engine.ended, '')
        host.play(engine.skip())
        self.assertEqual(engine.ended, 'completed')

    def test_reasons_of_the_end(self) -> None:
        """A pending attempt is kept, whatever ends the session."""
        for reason in End:
            host = build('saving', cubed=False)
            host.play(host.engine.close(reason))

            with self.subTest(reason=reason.name):
                self.assertEqual(host.events[-1].data['reason'], reason)
                self.assertFalse(host.settled[0].withdrawn)

    def test_broken_host(self) -> None:
        """An input never overtakes the answer to a demand."""
        engine = SessionEngine(SessionOptions())
        engine.open()

        with self.assertRaises(RuntimeError):
            engine.scrambled(0)

    def test_every_started_attempt_ends_once(self) -> None:
        """Each attempt that ran ends with one solve or one cancel."""
        host = build('solving', cubed=True)
        engine = host.engine
        host.play(engine.stop(PILOT, host.clock))
        host.play(engine.settle('retry'))
        host.play(engine.lose_source())
        host.play(engine.detach())
        host.play(engine.scrambled(0))
        host.play(engine.start(PILOT, 0))
        host.play(engine.close())

        started = 1 + sum(
            event.data.get('state') == 'solving' for event in host.events
        )
        ended = sum(
            event.topic in {SOLVE, CANCEL} for event in host.events
        )
        self.assertEqual(started, 2)
        self.assertEqual(ended, 2)
