"""Tests for the holds and the rotations a session writes down."""
import json
import re
import unittest
from typing import Any
from typing import ClassVar

from cubing_algs.algorithm import Algorithm
from cubing_algs.annotations import CubeOrientation
from cubing_algs.constants import ORIENTATION_FACE_MOVES
from cubing_algs.parsing import parse_moves
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.transform.invert import invert_moves
from cubing_algs.transform.timing import untime_moves
from cubing_algs.transform.translate import translate_moves
from cubing_algs.vcube import VCube

from term_timer.bluetooth.gyroscope import HoldTracker
from term_timer.doctor import generate_solve_diagnostics
from term_timer.engine.events import RecordedMove
from term_timer.engine.recording import place
from term_timer.engine.session import SessionEngine
from term_timer.engine.session import SessionOptions
from term_timer.methods.annotations import StepSummary
from term_timer.server.filters import reconstruction_markup
from term_timer.solve import Solve
from term_timer.tests.test_engine_session import MS
from term_timer.tests.test_engine_session import PILOT
from term_timer.tests.test_engine_session import SOURCE
from term_timer.tests.test_engine_session import MemoryHost
from term_timer.tests.test_gyroscope import SESSION
from term_timer.tests.test_gyroscope import THRESHOLD
from term_timer.transform import find_turn
from term_timer.transform import humanize_moves
from term_timer.transform import turn_hold


def read(moves: str, orientation: CubeOrientation = 'DF') -> str:
    """
    Read what was recorded as whoever did it.

    Args:
        moves: The timed moves, in the frame of the cube.
        orientation: The usual hold.

    Returns:
        The moves.

    """
    reorient = translate_moves(
        parse_moves(ORIENTATION_FACE_MOVES[orientation]),
    )

    return str(reorient(
        parse_moves(moves),
    ).transform(humanize_moves, untime_moves))


class TestPlace(unittest.TestCase):
    """A rotation is told late, and written where it happened."""

    def check(self, told: str, written: str) -> None:
        """Tell moves with their milliseconds, and read them back."""
        entries: list[RecordedMove] = []
        for entry in told.split():
            move, clock = entry.split('@')
            place(entries, RecordedMove(move, int(clock) * MS))

        self.assertEqual(
            ' '.join(f'{ move }@{ clock // MS }' for move, clock in entries),
            written,
        )

    def test_late_rotation(self) -> None:
        """It passes the moves done after it, and them only."""
        self.check('R@0 U@300 F@400 y@200', 'R@0 y@200 U@300 F@400')

    def test_rotations_keep_their_order(self) -> None:
        """Two rotations never change places."""
        self.check('R@0 y@200 U@300 x@100', 'R@0 y@200 x@200 U@300')

    def test_slice(self) -> None:
        """The one of a slice stays behind its two moves."""
        for told in ("L@0 R'@60 x@30", "L@0 x@30 R'@60"):
            with self.subTest(told):
                self.check(told, "L@0 R'@60 x@60")

    def test_no_slice(self) -> None:
        """Opposite faces are no slice too far apart, nor against."""
        self.check("L@0 R'@300 x@100", "L@0 x@100 R'@300")
        self.check('L@0 R@60 x@30', 'L@0 x@30 R@60')

    def test_late_move(self) -> None:
        """A move told after the rotation following it goes before."""
        self.check('R@0 y@200 U@100', 'R@0 U@100 y@200')
        self.check('R@0 y@200 U@250', 'R@0 y@200 U@250')


class TestHolds(unittest.TestCase):
    """The holds, by the centers of a cube."""

    def test_turns(self) -> None:
        """Two rotations at most lead from a hold to any other."""
        for origin in ORIENTATION_FACE_MOVES:
            for target in ORIENTATION_FACE_MOVES:
                turn = find_turn(origin, target)
                self.assertLessEqual(len(turn.split()), 2)
                self.assertEqual(turn_hold(origin, turn), target)


class TestStartingHold(unittest.TestCase):
    """A solve is read from the hold the cube really has."""

    def setUp(self) -> None:
        """Scramble a cube held in DF."""
        self.host = MemoryHost(SessionOptions(orientation='DF'))
        self.engine = self.host.engine
        self.host.play(self.engine.open())
        self.host.play(
            self.engine.attach(SOURCE, SOLVED_FACELETS_3x3x3, 'GAN'),
        )
        self.host.turn("R U R' U'")
        self.assertEqual(self.engine.state, 'scrambled')

    @staticmethod
    def held(moves: str, hold: str) -> str:
        """
        Name moves as the cube does.

        Args:
            moves: What whoever holds it does.
            hold: How it is held.

        Returns:
            The moves, in its frame.

        """
        cube = VCube()
        if turn := ORIENTATION_FACE_MOVES[hold]:
            cube.rotate(turn)
        # The center facing each side is the name of the face there
        sides = dict(zip('URFDLB', cube.state[4::9], strict=True))

        return ' '.join(sides[move[0]] + move[1:] for move in moves.split())

    def stop(self) -> str:
        """
        End the solve, and read it.

        Returns:
            What was recorded, as whoever did it.

        """
        self.host.play(self.engine.stop(PILOT, self.host.clock))

        return read(self.host.kept[0].timed_moves)

    def test_usual_hold(self) -> None:
        """Nothing is added to a cube held as usual."""
        self.host.turn(self.held('R U F', 'DF'))
        self.assertEqual(self.stop(), 'R U F')

    def test_every_hold(self) -> None:
        """The moves are the ones done, whatever the hold."""
        for hold in ORIENTATION_FACE_MOVES:
            with self.subTest(hold=hold):
                self.setUp()
                self.engine.take_hold(hold, self.host.clock)
                self.host.turn(self.held('R U F', hold), step=400 * MS)
                read_back = self.stop().split()
                self.assertEqual(read_back[-3:], ['R', 'U', 'F'])
                self.assertEqual(
                    ' '.join(read_back[:-3]), find_turn('DF', hold),
                )
                self.assertEqual(
                    self.host.kept[0].time, 800 * MS,
                )

    def test_rotation_during_the_inspection(self) -> None:
        """Looking around leaves nothing, the last hold does."""
        for turn in ('y', "y'", 'x', "x'", "y'"):
            self.host.clock += 100 * MS
            self.engine.rotation(turn, self.host.clock)
        hold = self.engine.held
        self.host.turn(self.held('R U F', hold), step=400 * MS)
        self.assertEqual(
            self.stop(), f'{ find_turn("DF", hold) } R U F',
        )

    def test_rotation_told_too_late(self) -> None:
        """A rotation done before the first move is part of the hold."""
        date = self.host.clock + 50 * MS
        self.host.turn(self.held('R', 'DL'))
        self.engine.rotation("y'", date)
        self.host.turn(self.held('U', 'DL'), step=400 * MS)
        self.assertEqual(self.stop(), 'y R U')

    def test_rotation_told_too_early(self) -> None:
        """A first move told after the rotation following it is before."""
        self.engine.rotation("y'", self.host.clock + 200 * MS)
        self.host.turn(self.held('R', 'DF'))
        self.host.turn(self.held('U', 'DL'), step=400 * MS)
        self.assertEqual(self.stop(), 'R y U')

    def test_hold_told_twice(self) -> None:
        """A rotation, then the hold it leads to, are one change."""
        self.engine.rotation("y'", self.host.clock)
        hold = self.engine.held
        self.engine.take_hold(hold, self.host.clock)
        self.assertEqual(len(self.engine.holds), 1)

    def test_gesture(self) -> None:
        """A decision is read from the real hold, a U being no D."""
        self.engine.take_hold('UF', self.host.clock)
        for move in ('U', 'R', "U'", "R'"):
            self.host.turn(move, step=400 * MS)
        self.assertEqual(self.engine.state, 'saving')
        self.host.turn(self.held("U U'", 'UF'), step=400 * MS)
        self.assertEqual(self.host.settled[0].verdict, 'save')
        self.assertFalse(self.host.settled[0].ending)

    def test_flip(self) -> None:
        """The cube turned over and back saves, in front of a decision only."""
        for move in ('U', 'R', "U'", "R'"):
            for turn in ('x2', 'x2'):
                self.host.clock += 200 * MS
                self.engine.rotation(turn, self.host.clock)
            self.host.turn(move, step=400 * MS)
        self.assertEqual(self.engine.state, 'saving')
        self.assertEqual(self.host.settled, [])
        for turn in ('x2', 'x2'):
            self.host.clock += 300 * MS
            self.engine.rotation(turn, self.host.clock)
        self.assertIsNotNone(self.engine.demand)
        self.host.play([])
        self.assertEqual(self.host.settled[0].verdict, 'save')
        self.assertFalse(self.host.settled[0].ending)

    def test_source_lost(self) -> None:
        """Another cube is not held like the one before it."""
        self.engine.take_hold('UF', self.host.clock)
        self.host.play(self.engine.lose_source())
        self.assertEqual(self.engine.held, 'DF')


class TestRecordedSolves(unittest.TestCase):
    """The five solves of the session, through the tracker and the engine."""

    # What the solver did for sure: algorithms known by heart
    ALGORITHMS: ClassVar[dict[str, tuple[str, ...]]] = {
        'G-1': ("M' M' U M U U M' U M' M' U'",),
        'G-3': ("R U R' y' R R u' R U' R' U R' u R R U'",),
        'G-4': ("R U R' U R U' R' U' R' F R F'",),
    }

    @staticmethod
    def play(  # ruff: ignore[complex-structure]
            entries: list[dict[str, Any]],
    ) -> dict[str, str]:
        """
        Play the session again.

        Args:
            entries: What was recorded.

        Returns:
            The moves of each solve, in the frame of the cube.

        """
        tracker = HoldTracker('DF', THRESHOLD)
        solves: dict[str, str] = {}
        engine: SessionEngine | None = None
        # Solved when the session began
        cube = VCube()
        cue = ''
        for entry in entries:
            event = entry['event']
            if event == 'cue':
                cue = entry['id']
            elif event == 'result' and entry['id'] == 'T-moves':
                tracker.anchor('DF')
            elif event == 'scramble':
                # Noted as it was shown, for a cube held in DF
                shown = translate_moves(
                    parse_moves(ORIENTATION_FACE_MOVES['DF']),
                )(parse_moves(entry['moves']))
                host = MemoryHost(
                    SessionOptions(orientation='DF'), (str(shown),),
                )
                engine = host.engine
                host.play(engine.open())
                host.play(engine.attach(SOURCE, cube.state, 'GAN'))
                engine.take_hold(tracker.hold, entry['clock'])
            elif event == 'gyro':
                for turn in tracker.take(entry['quaternion'], entry['clock']):
                    if engine is not None and not engine.demand:
                        engine.rotation(turn.move, turn.clock)
            elif event == 'move' and engine is None:
                cube.rotate(entry['move'])
            elif event == 'move' and engine is not None:
                cube.rotate(entry['move'])
                host.play(engine.move(entry['move'], entry['clock']))
                if host.kept:
                    solves[cue] = host.kept[0].timed_moves
                    engine = None

        return solves

    def test_analysis(self) -> None:
        """The hold a solve opens with changes no figure of it."""
        solution = "R@0 U@300 R'@600 y@800 U'@1100 F@1900 R@2100 U@2400"
        solve, held = (
            Solve(1, 2400 * MS, "R U R' U'", moves=f'{ lead }{ solution }')
            for lead in ('', 'x2@0 y@0 ')
        )
        for name in (
                'tps', 'move_speed', 'fluency', 'all_pause_time',
                'execution_pauses', 'all_missed_moves', 'rotations',
        ):
            with self.subTest(name):
                self.assertEqual(getattr(held, name), getattr(solve, name))
        steps = [
            [step['qtm'] for step in analysed.method_applied.summary]
            for analysed in (held, solve)
            if analysed.method_applied is not None
        ]
        self.assertEqual(steps[0], steps[1])
        self.assertEqual(
            [
                (issue['metric_name'], issue['impact_seconds'])
                for issue in generate_solve_diagnostics(held)
            ],
            [
                (issue['metric_name'], issue['impact_seconds'])
                for issue in generate_solve_diagnostics(solve)
            ],
        )

    def test_solves(self) -> None:
        """The algorithms known are found in what is read."""
        solves = self.play([
            json.loads(line)
            for line in SESSION.read_text('utf-8').splitlines()
        ])
        self.assertEqual(sorted(solves), [f'G-{ n }' for n in range(1, 6)])

        for name, moves in solves.items():
            with self.subTest(solve=name):
                clocks = [int(move.split('@')[1]) for move in moves.split()]
                self.assertEqual(clocks, sorted(clocks))
                for algorithm in self.ALGORITHMS.get(name, ()):
                    self.assertIn(algorithm, read(moves))
                # Looking around is all there, and not counted
                rotations = [move for move in moves.split() if move[0] in 'xyz']
                solve = Solve(1, 10 ** 10, '', moves=moves)
                self.assertLess(solve.rotations, len(rotations))

    def test_rotations_are_no_moves(self) -> None:
        """A rotation is time between two moves, never a move."""
        solves = self.play([
            json.loads(line)
            for line in SESSION.read_text('utf-8').splitlines()
        ])

        for name, moves in solves.items():
            turned, still = (
                Solve(1, 10 ** 10, '', moves=' '.join(kept))
                for kept in (
                    moves.split(),
                    [m for m in moves.split() if m[0] not in 'xyz'],
                )
            )
            for figure in (
                    'recorded_count', 'move_speed', 'fluency', 'tps',
                    'recognition_time', 'execution_time', 'execution_percent',
                    'execution_pauses', 'execution_pause_time',
                    'step_pauses', 'step_pause_time', 'aufs',
                    'all_missed_moves', 'step_missed_moves',
                    'transition_missed_moves',
            ):
                with self.subTest(solve=name, figure=figure):
                    self.assertEqual(
                        getattr(turned, figure), getattr(still, figure),
                    )

            assert turned.method_applied is not None  # ruff: ignore[assert]
            assert still.method_applied is not None  # ruff: ignore[assert]
            for seen, alone in zip(
                    turned.method_applied.summary,
                    still.method_applied.summary, strict=True,
            ):
                for figure in (
                        'name', 'qtm', 'total', 'execution', 'recognition',
                        'post_pause', 'total_percent', 'aufs',
                ):
                    with self.subTest(
                            solve=name, step=alone['name'], figure=figure,
                    ):
                        self.assertEqual(
                            dict(seen)[figure], dict(alone)[figure],
                        )

    def test_aufs_are_marked(self) -> None:
        """Every AUF counted is marked, however the cube is held."""
        solves = self.play([
            json.loads(line)
            for line in SESSION.read_text('utf-8').splitlines()
        ])
        counted = 0

        for name, moves in solves.items():
            solve = Solve(1, 10 ** 10, '', moves=moves)
            assert solve.method_applied is not None  # ruff: ignore[assert]
            for step in solve.method_applied.summary:
                if step['type'] == 'virtual' or not step['moves']:
                    continue
                for tag, turns in zip(
                        ('pre-auf', 'post-auf'), step['aufs'], strict=True,
                ):
                    with self.subTest(solve=name, step=step['name'], tag=tag):
                        marked = re.findall(
                            rf'\[{ tag }\]([^\[]+)',
                            reconstruction_markup(step),
                        )
                        self.assertEqual(
                            sum(1 + ('2' in move) for move in marked),
                            turns or 0,
                        )
                        counted += turns or 0

        self.assertGreater(counted, 0)


class TestSteps(unittest.TestCase):
    """Each step is read from the hold the ones before it left."""

    moves: ClassVar[dict[str, str]]
    scrambles: ClassVar[dict[str, str]]

    @classmethod
    def setUpClass(cls) -> None:
        """Play the recorded solves once, with the scramble of each."""
        entries = [
            json.loads(line)
            for line in SESSION.read_text('utf-8').splitlines()
        ]
        cls.moves = TestRecordedSolves.play(entries)
        cls.scrambles = {}
        cue = ''
        for entry in entries:
            if entry['event'] == 'cue':
                cue = entry['id']
            elif entry['event'] == 'scramble':
                # Noted as it was shown, for a cube held in DF
                cls.scrambles[cue] = str(translate_moves(
                    parse_moves(ORIENTATION_FACE_MOVES['DF']),
                )(parse_moves(entry['moves'])))

    @staticmethod
    def steps(solve: Solve) -> list[StepSummary]:
        """
        Analyse a solve.

        Returns:
            Its steps, without the virtual ones.

        """
        if solve.method_applied is None:
            return []

        return [
            step for step in solve.method_applied.summary
            if step['type'] in {'step', 'substep'}
        ]

    def build(self, name: str) -> Solve:
        """
        Build a recorded solve.

        Returns:
            The solve, held in DF as usual.

        """
        moves = self.moves[name]
        solve = Solve(
            1, int(moves.split('@')[-1]) * MS, self.scrambles[name],
            moves=moves,
        )
        solve.orientation_faces = 'DF'

        return solve

    def test_whole_solve(self) -> None:
        """Put together, the steps are the whole solve as it was done."""
        for name in self.moves:
            with self.subTest(solve=name):
                solve = self.build(name)
                self.assertGreater(len(self.steps(solve)), 4)
                self.assertEqual(
                    ' '.join(
                        str(step['moves_humanized'].transform(untime_moves))
                        for step in self.steps(solve)
                    ),
                    read(self.moves[name]),
                )

    def test_slice_ending_a_step(self) -> None:
        """The rotation of a slice stays with it, not with the next step."""
        oll = "M L' U U L U L' U L U M'"
        pll = "R U R' F' R U R' U' R' F R R U' R'"
        turned = parse_moves(self.record(f'{ oll } { pll }'))
        solve = Solve(
            1, 10 ** 10, str(Algorithm(
                move for move in turned if not move.is_rotation_move
            ).transform(untime_moves, invert_moves)),
            moves=str(turned),
        )
        solve.orientation_faces = 'UF'
        steps = [
            str(step['moves_humanized'].transform(untime_moves))
            for step in self.steps(solve)
        ]

        self.assertEqual(steps, [oll, pll])

    @staticmethod
    def record(moves: str) -> str:
        """
        Turn a cube held in UF, seen by its gyroscope.

        Args:
            moves: What is done, the slices of M included.

        Returns:
            What the cube tells, a slice being two faces and a rotation.

        """
        slices = {'M': "R L' x'", "M'": "R' L x"}
        hold, clock, told = 'UF', 0, []
        for move in moves.split():
            clock += 200
            for index, part in enumerate(slices.get(move, move).split()):
                if part[0] in 'xyz':
                    hold = turn_hold(hold, part)
                    name = part
                else:
                    name = TestStartingHold.held(part, hold)
                told.append(f'{ name }@{ clock + index * 20 }')

        return ' '.join(told)
