"""Tests for the rules of a drill."""
import unittest

from cubing_algs.algorithm import Algorithm
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3

from term_timer.engine.drill import DrillEngine
from term_timer.engine.drill import DrillMove
from term_timer.engine.events import Event
from term_timer.engine.events import State
from term_timer.engine.session import SessionOptions

MS = 1_000_000

CUBE = 'c1'

SEXY = "R U R' U'"


class DrillTestCase(unittest.TestCase):
    """A drill, on a cube or by hand."""

    @staticmethod
    def drill(
            algorithm: str = SEXY, *,
            cubed: bool = True, orientation: str = 'UF',
            countdown: int = 0, solves: int = 0,
    ) -> DrillEngine:
        """
        Open a drill, up to its first rep.

        Returns:
            The engine.

        """
        engine = DrillEngine(
            SessionOptions(
                orientation=orientation, countdown=countdown, solves=solves,
                show_steps=False,
            ),
            Algorithm.parse_moves(algorithm),
        )
        engine.open()
        if cubed:
            engine.attach(CUBE, SOLVED_FACELETS_3x3x3)

        return engine

    @staticmethod
    def turn(engine: DrillEngine, moves: str, start: int = 0) -> list[Event]:
        """
        Turn the cube, a move every tenth of a second.

        Returns:
            What comes of it.

        """
        events = []
        for index, move in enumerate(moves.split()):
            clock = (start + index * 100) * MS
            events += (
                engine.rotation(move, clock) if move[0] in 'xyz'
                else engine.move(move, clock)
            )

        return events


class TestMoves(DrillTestCase):
    """What is the algorithm, and what is not."""

    def test_complete(self) -> None:
        """The algorithm is over, however its half turns are made."""
        for algorithm, moves in (
                ('U R', 'U R'), ("U' R'", "U' R'"), ('U2', 'U U'),
                ('U2', "U' U'"), ('U2', 'U2'), ("U R' U2", "U R' U U"),
                ("U R' U2", "U R' U' U'"), ('U2 U', 'U U U'),
                ('U R y', 'U R y'),
        ):
            with self.subTest(algorithm=algorithm, moves=moves):
                engine = self.drill(algorithm)
                self.turn(engine, moves)
                self.assertIs(engine.state, State.STOP)
                self.assertEqual(engine.result.flag, '')
                self.assertEqual(
                    engine.result.time, (len(moves.split()) - 1) * 100 * MS,
                )

    def test_bad_move(self) -> None:
        """A wrong move ends the session, and says what was expected."""
        for algorithm, moves, move, expected in (
                ("U' R", 'U', 'U', "U'"), ('U R', "U'", "U'", 'U'),
                ('U R', 'R', 'R', 'U'), ('U2 R', "U U'", "U'", 'U2'),
                ('U2 R', 'R', 'R', 'U2'), ('U2 R', 'U R', 'R', 'U2'),
                (SEXY, 'R U y', 'y', "R'"), (SEXY, 'x', 'x', 'R'),
        ):
            with self.subTest(algorithm=algorithm, moves=moves):
                engine = self.drill(algorithm)
                events = self.turn(engine, moves)
                self.assertEqual(events[-2:], [
                    Event('session.cancel', {
                        'counter': 1, 'reason': 'bad_move',
                        'move': move, 'expected': expected,
                    }),
                    Event('session.end', {'reason': 'closed'}),
                ])

    def test_held_otherwise(self) -> None:
        """The moves are the ones of the solver, however the cube is held."""
        for orientation, moves, wrong in (
                ('DF', "L D L' D'", 'D'), ('RF', "D R D' R'", 'R'),
                ('FR', "U F U' F'", 'F'),
        ):
            with self.subTest(orientation):
                engine = self.drill(orientation=orientation)
                self.turn(engine, moves)
                self.assertIs(engine.state, State.STOP)
                engine = self.drill(orientation=orientation)
                cancel = self.turn(engine, wrong)[-2]
                self.assertEqual(
                    (cancel.data['move'], cancel.data['expected']), ('U', 'R'),
                )


class TestRotations(DrillTestCase):
    """A rotation in the algorithm, read by a gyroscope."""

    ALGORITHM = 'R x U R'

    def follow(
            self, algorithm: str = ALGORITHM, solves: int = 0,
    ) -> DrillEngine:
        """
        Open a drill on a cube whose gyroscope tells its hold.

        Returns:
            The engine.

        """
        engine = self.drill(algorithm, solves=solves)
        engine.take_hold('UF', 0)

        return engine

    def test_moves_after_a_rotation(self) -> None:
        """The faces are the ones of the solver, once it is turned."""
        # x brings the face in front above
        engine = self.follow()
        self.turn(engine, 'R x F R')
        self.assertIs(engine.state, State.STOP)

        engine = self.follow()
        cancel = self.turn(engine, 'R x U')[-2]
        self.assertEqual(cancel.data['expected'], 'U')
        self.assertNotEqual(cancel.data['move'], 'U')

    def test_next_rep(self) -> None:
        """The next rep starts from the hold the last one left."""
        engine = self.follow(solves=2)
        self.turn(engine, 'R x F R')
        engine.kept([], saved=False)
        self.turn(engine, 'R x D R', 1000)
        self.assertIs(engine.state, State.STOP)
        self.assertEqual(engine.result.time, 300 * MS)

    def test_late_rotation(self) -> None:
        """The moves done before it is known wait for it."""
        engine = self.follow()
        engine.move('R', 0)
        self.assertEqual(engine.move('F', 200 * MS), [])
        self.assertEqual(engine.move('R', 300 * MS), [])
        engine.rotation('x', 100 * MS)
        self.assertIs(engine.state, State.STOP)
        self.assertEqual(engine.result.time, 300 * MS)
        self.assertEqual(
            [entry.move for entry in engine.result.moves],
            ['R', 'x', 'F', 'R'],
        )

    def test_late_last_rotation(self) -> None:
        """A move of the next rep waits for the end of this one."""
        engine = self.follow('R x', solves=2)
        engine.move('R', 0)
        engine.move('R', 300 * MS)
        engine.rotation('x', 100 * MS)
        self.assertIs(engine.state, State.STOP)
        self.assertEqual(engine.result.time, 100 * MS)
        engine.kept([], saved=False)
        self.assertIs(engine.state, State.SOLVING)

    def test_missing_rotation(self) -> None:
        """A rotation never done ends the session, a while later."""
        engine = self.follow()
        engine.move('R', 0)
        engine.move('F', 200 * MS)
        events = engine.move('R', 900 * MS)
        self.assertEqual(events[-2].data['expected'], 'x')
        self.assertEqual(events[-1].topic, 'session.end')

    def test_without_a_gyroscope(self) -> None:
        """Nothing is waited for from a cube which tells no rotation."""
        engine = self.drill(self.ALGORITHM)
        engine.move('R', 0)
        self.assertEqual(
            engine.move('U', 100 * MS)[-1].topic, 'session.end',
        )


class TestReps(DrillTestCase):
    """From one rep to the next."""

    def test_chained(self) -> None:
        """The cube goes on as it is, up to the last rep."""
        engine = self.drill(solves=2)
        self.turn(engine, SEXY)
        events = engine.kept([], saved=False)
        self.assertEqual(
            [event.data.get('state') for event in events],
            [None, 'init', 'scrambled'],
        )
        self.assertEqual(engine.counter, 2)
        self.turn(engine, SEXY, 900)
        events = engine.kept([], saved=False)
        self.assertEqual(events[-1].data, {'reason': 'completed'})

    def test_by_hand(self) -> None:
        """Two keys make a rep."""
        engine = self.drill(cubed=False)
        self.assertIs(engine.state, State.SCRAMBLED)
        engine.start(CUBE, 100)
        engine.stop(CUBE, 400)
        self.assertEqual((engine.result.time, engine.result.flag), (300, ''))

    def test_stopped_by_a_key(self) -> None:
        """A rep begun is one, a rep not begun is none."""
        engine = self.drill()
        self.turn(engine, 'R U')
        engine.stop(CUBE, 700 * MS)
        self.assertEqual(
            (engine.result.time, engine.result.flag), (700 * MS, ''),
        )

        engine = self.drill()
        engine.start(CUBE, 0)
        events = engine.stop(CUBE, 700)
        self.assertEqual(events[0].data['reason'], 'misfire')
        self.assertIs(engine.state, State.SCRAMBLED)

    def test_countdown(self) -> None:
        """A key starts the inspection, whose end starts the time."""
        for cubed in (True, False):
            with self.subTest(cubed=cubed):
                engine = self.drill(countdown=3, cubed=cubed)
                self.assertIs(engine.state, State.SCRAMBLED)
                event = engine.start(CUBE, 0)[0]
                self.assertEqual(event.data['state'], 'inspecting')
                self.assertEqual(event.data['countdown'], 3)
                engine.start(CUBE, 5)
                self.assertIs(engine.state, State.SOLVING)

    def test_move_during_the_inspection(self) -> None:
        """It starts the rep, and is its first move."""
        engine = self.drill(countdown=3)
        engine.start(CUBE, 0)
        self.turn(engine, SEXY, 1000)
        self.assertEqual(engine.result.time, 300 * MS)
        self.assertEqual(len(engine.result.moves), 4)


class TestCube(DrillTestCase):
    """The cube comes and goes."""

    def test_attached(self) -> None:
        """A rep not started is made on the cube that arrives."""
        engine = self.drill(cubed=False)
        events = engine.attach(CUBE, SOLVED_FACELETS_3x3x3)
        self.assertEqual(events[0].data['state'], 'scrambled')
        self.turn(engine, SEXY)
        self.assertIs(engine.state, State.STOP)

    def test_lost(self) -> None:
        """The session waits for it, the rep under way being lost."""
        for moves, topics in (
                ('', ['session.state']),
                ('R U', ['session.cancel', 'session.state']),
        ):
            with self.subTest(moves=moves):
                engine = self.drill()
                self.turn(engine, moves)
                events = engine.lose_source()
                self.assertEqual([event.topic for event in events], topics)
                self.assertIs(engine.state, State.INIT)
                engine.attach(CUBE, SOLVED_FACELETS_3x3x3)
                self.turn(engine, SEXY)
                self.assertIs(engine.state, State.STOP)

    def test_detached(self) -> None:
        """The session goes on by hand."""
        engine = self.drill()
        self.assertEqual(engine.detach()[0].data['state'], 'scrambled')
        self.assertFalse(engine.current.cubed)
        engine.start(CUBE, 0)
        engine.stop(CUBE, 5)
        self.assertEqual(engine.result.time, 5)

    def test_moves_nobody_waits_for(self) -> None:
        """A move is heard by hand, before a rep and after the end."""
        by_hand = self.drill(cubed=False)
        self.assertEqual(by_hand.move('R', 0), [])
        self.assertEqual(by_hand.rotation('y', 0), [])

        engine = self.drill('U')
        engine.enter(State.INIT)
        self.assertEqual(engine.move('U', 0), [])

    def test_not_on_a_cube(self) -> None:
        """A rep made by hand follows no move."""
        engine = self.drill('U', cubed=False)
        self.assertEqual(engine.execute(DrillMove('U', 0)), [])


if __name__ == '__main__':
    unittest.main()
