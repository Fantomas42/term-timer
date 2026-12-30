"""Tests for the parts of the engine, compared to version 1."""
import ast
import unittest
from pathlib import Path
from random import Random
from typing import Final

from cubing_algs.algorithm import Algorithm
from cubing_algs.constants import ORIENTATION_FACE_MOVES
from cubing_algs.move import Move
from cubing_algs.parsing import parse_moves
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.transform.translate import translate_moves
from cubing_algs.vcube import VCube

import term_timer.engine
from term_timer.constants import SECOND
from term_timer.engine.checks import LATE_THRESHOLD
from term_timer.engine.checks import MoveChecks
from term_timer.engine.cube import FollowedCube
from term_timer.engine.events import Reason
from term_timer.engine.events import RecordedMove
from term_timer.engine.events import Result
from term_timer.engine.progress import ScrambleProgress
from term_timer.engine.progress import Status
from term_timer.engine.steps import StepTracker
from term_timer.solve import Solve

MS: Final = 1_000_000

FACES: Final = ('U', 'R', 'F', 'D', 'L', 'B')

# Where 120 random moves, rotations included, led the cube of version 1
FORMER_CUBES: Final = {
    30: 'RDFLFBRDLDRRDLRFLFBBBRUFUUUBBLFBFLBLDUDURFUURULFDDRDLB',
    60: 'BLLUDRURLDDDFBLBRDFFBRLLUFLRUUBUBRBBRBLFFUFLFFDUURDRDD',
    90: 'RRDLRFFDLULLFFRUURULFBUDFRBDBLBLFRBBDURUBDDULBDFFDRULB',
    120: 'LDBUBRBLURFUDLBDFULDFUDBULBFFRRFURRBFBDFRLFBLRRDLUDLUD',
}

# What would give the engine a clock, a file, a socket or a screen
FORBIDDEN: Final = frozenset({
    'asyncio', 'datetime', 'logging', 'pathlib', 'random', 'rich',
    'socket', 'threading', 'time', 'websockets',
    'term_timer.config', 'term_timer.in_out', 'term_timer.interface',
})


def reorient(algorithm: Algorithm) -> Algorithm:
    """
    Translate to the frame of a solver holding the cube in DF.

    Returns:
        The moves, as the solver names them.

    """
    return translate_moves(
        parse_moves(ORIENTATION_FACE_MOVES['DF']),
    )(algorithm)


class TestPurity(unittest.TestCase):
    """The engine reads no clock, no file, no socket and no screen."""

    def test_imports(self) -> None:
        """No module of the engine imports what it may not use."""
        directory = Path(str(term_timer.engine.__file__)).parent

        for path in directory.glob('*.py'):
            imported: set[str] = set()
            for node in ast.walk(ast.parse(path.read_text('utf-8'))):
                if isinstance(node, ast.Import):
                    imported.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    imported.add(str(node.module))

            with self.subTest(module=path.name):
                self.assertFalse({
                    name for name in imported
                    for forbidden in FORBIDDEN
                    if name == forbidden or name.startswith(f'{ forbidden }.')
                })


class TestFollowedCube(unittest.TestCase):
    """The cube is followed the way version 1 followed it."""

    def test_same_as_version_1(self) -> None:
        """Moves mixed with rotations give the same cube, held or not."""
        rng = Random(7)  # ruff: ignore[suspicious-non-cryptographic-random-usage]
        cube = FollowedCube(SOLVED_FACELETS_3x3x3)

        for index in range(120):
            cube.follow(
                rng.choice([*FACES, 'x', 'y', 'z']) + rng.choice(['', "'"]),
            )
            if (index + 1) in FORMER_CUBES:
                self.assertTrue(cube.reached(FORMER_CUBES[index + 1]))

    def test_reached_however_it_is_held(self) -> None:
        """A rotation of the whole cube does not change where it is."""
        target = VCube(size=3)
        target.rotate("R U R' U'")

        cube = FollowedCube(SOLVED_FACELETS_3x3x3)
        for move in ('R', 'U', "R'"):
            cube.follow(move)
        self.assertFalse(cube.reached(target.state))
        cube.follow("U'")
        target.rotate('y')

        self.assertTrue(cube.reached(target.state))


class TestScrambleProgress(unittest.TestCase):
    """The scramble is compared move by move, like version 1."""

    def report(self, applied: str, expected: str = "R U2 F'") -> tuple[
            Status, int, str]:
        """
        Apply moves on a scramble, both in the frame of the solver.

        Returns:
            The status, the moves done and the next one.

        """
        progress = ScrambleProgress(
            parse_moves(expected), lambda algorithm: algorithm,
        )
        for index, move in enumerate(applied.split()):
            progress.follow(Move(f'{ move }@{ index * 200 }'))

        report = progress.report(complete=False)
        self.assertEqual(report['total'], 3)

        return report['status'], report['done'], report['next']

    def test_statuses(self) -> None:
        """Each way of standing against the scramble has its status."""
        for applied, expected in (
                ('', (Status.ON_TRACK, 0, 'R')),
                ('R', (Status.ON_TRACK, 1, 'U2')),
                ("R'", (Status.WRONG_DIRECTION, 0, 'R')),
                ('L', (Status.WRONG_FACE, 0, 'R')),
                # The first half of a double move, either way around
                ('R U', (Status.ON_TRACK, 1, 'U2')),
                ("R U'", (Status.ON_TRACK, 1, 'U2')),
                ('R U U', (Status.ON_TRACK, 2, "F'")),
                # Going on past a mistake is another mistake
                ("R' U", (Status.WRONG_FACE, 0, 'R')),
                ("R U U F' B", (Status.WRONG_FACE, 3, '')),
        ):
            with self.subTest(applied=applied):
                self.assertEqual(self.report(applied), expected)

    def test_undone_moves_are_forgotten(self) -> None:
        """Coming back to the start counts as nothing applied."""
        self.assertEqual(
            self.report("L L'"), (Status.ON_TRACK, 0, 'R'),
        )

    def test_rotation_before_the_first_move(self) -> None:
        """Turning the cube around is no part of a scramble."""
        progress = ScrambleProgress(parse_moves('R'), reorient)

        self.assertFalse(progress.follow(Move('y@0')))
        self.assertTrue(progress.follow(Move('R@10')))
        self.assertTrue(progress.follow(Move('y@20')))

    def test_complete_by_another_path(self) -> None:
        """The state of the cube decides, not the moves."""
        progress = ScrambleProgress(parse_moves('R U'), reorient)
        progress.follow(Move('R@0'))

        self.assertEqual(
            progress.report(complete=True),
            {
                'applied': 'L',
                'next': '',
                'done': 2,
                'total': 2,
                'status': 'complete',
            },
        )

    def test_measured_once_complete(self) -> None:
        """Every move made counts, undone or not, but no rotation."""
        for moves, expected in (
                ('R@1000 U@1500 U@3000', (2000, 3)),
                # A mistake corrected on the way
                ("R@1000 L@1200 L'@1400 U@2000 U@3000", (2000, 5)),
                # A false start, undone, is part of the time too
                ("L@1000 L'@1400 R@4000 U@4500 U@5000", (4000, 5)),
                # The cube turned around before, and on the way
                ('y@200 R@1000 y@1200 U@1500 U@3000', (2000, 3)),
        ):
            with self.subTest(moves):
                progress = ScrambleProgress(parse_moves('R U2'), reorient)
                for move in parse_moves(moves):
                    progress.follow(move)
                    report = progress.report(complete=False)
                    self.assertNotIn('time', report)
                    self.assertNotIn('qtm', report)

                report = progress.report(complete=True)
                time, qtm = expected
                self.assertEqual(report['time'], time * MS)
                self.assertEqual(report['qtm'], qtm)

    def test_nothing_to_measure(self) -> None:
        """A cube scrambled already, or by one move, took no time."""
        for moves in ('', 'R@1000'):
            with self.subTest(moves):
                progress = ScrambleProgress(parse_moves('R'), reorient)
                for move in parse_moves(moves):
                    progress.follow(move)
                self.assertNotIn('time', progress.report(complete=True))


class TestRecordedScrambles(unittest.TestCase):
    """Scrambles applied on a real cube, turned around on the way."""

    CASES: Final = (
        (
            ("F@3959546374 L@3959546735 D@3959547335 L'@3959547724 "
            "D@3959549974 y@3959550034 "
            "F'@3959551534 D'@3959551895 "
            "F@3959552855 D'@3959553245 F'@3959555076"),
            "F R U R' d R' U' R U' R'",
        ),
        (
            ("B'@3959864761 L'@3959865782 D'@3959866892 "
            "L@3959867522 D'@3959868602 y'@3959868663 "
            "B@3959869892 D@3959870612 B'@3959871483 "
            "D@3959872292 B@3959873012"),
            "B' R' U' R d' R U R' U R",
        ),
        (
            ("B@3973238994 z@3973239144 "
            "B'@3973241724 D'@3973242744 R'@3973245384 D@3973246854 "
            "R'@3973248893 y'@3973249044 B@3973250453 R@3973251444 "
            "B'@3973252404 R@3973253124 B@3973254685"),
            "f B' R' U' R d' R U R' U R",
        ),
    )

    def test_completed(self) -> None:
        """The cube reaches the state of the scramble at the last move."""
        for applied, expected in self.CASES:
            with self.subTest(expected):
                target = VCube(size=3)
                target.rotate(f'z2 { expected }')
                cube = FollowedCube(SOLVED_FACELETS_3x3x3)
                reached = []
                for move in parse_moves(applied):
                    cube.follow(str(move.untimed))
                    reached.append(cube.reached(target.state))

                self.assertEqual(
                    reached, [False] * (len(reached) - 1) + [True],
                )

    def test_spelled_as_expected(self) -> None:
        """A rotation is told as the wide move it was made of."""
        for applied, expected in self.CASES[:2]:
            with self.subTest(expected):
                progress = ScrambleProgress(parse_moves(expected), reorient)
                for move in parse_moves(applied):
                    progress.follow(move)
                report = progress.report(complete=False)
                self.assertEqual(report['applied'], expected)
                self.assertEqual(report['done'], report['total'])

    def test_past_the_end(self) -> None:
        """A move after the last one is a mistake, not a crash."""
        applied, expected = self.CASES[0]
        progress = ScrambleProgress(parse_moves(expected), reorient)
        for move in parse_moves(f'{ applied } B@3959555076'):
            progress.follow(move)
        report = progress.report(complete=False)
        self.assertEqual(report['applied'], f'{ expected } L')
        self.assertEqual(report['status'], Status.WRONG_FACE)


class TestStepTracker(unittest.TestCase):
    """Steps are dated by the move completing them."""

    def test_one_move_completes_several_steps(self) -> None:
        """The last move of a solved F2L completes the last layer too."""
        tracker = StepTracker('cf4op', 'DF')
        cube = VCube(size=3)
        cube.rotate('F')

        self.assertEqual(
            tracker.follow(cube.state, [RecordedMove('F', 0)], 0), [],
        )

        cube.rotate("F'")
        steps = tracker.follow(
            cube.state,
            [RecordedMove('F', 0), RecordedMove("F'", SECOND)],
            SECOND,
        )

        self.assertEqual(
            [(step['name'], step['index']) for step in steps],
            [
                ('Cross', 0),
                ('F2L FR', 1), ('F2L FL', 2), ('F2L BR', 3), ('F2L BL', 4),
                ('OLL', 5), ('PLL', 6),
            ],
        )
        self.assertEqual(steps[0]['delta'], SECOND)
        self.assertEqual(steps[1]['delta'], 0)
        self.assertEqual(
            tracker.follow(cube.state, [], SECOND), [],
        )


class TestMoveChecks(unittest.TestCase):
    """What no real solve can show is seen."""

    @staticmethod
    def reasons(
            *moves: tuple[int, int | None, int | None],
    ) -> tuple[Reason, ...]:
        """
        Check moves given as clock, serial and arrival.

        Returns:
            What makes them impossible.

        """
        checks = MoveChecks()
        for clock, serial, arrival in moves:
            checks.follow(clock, serial, arrival)

        return checks.reasons

    def test_honest_moves(self) -> None:
        """Regular moves pass, around the end of the counter as well."""
        self.assertEqual(self.reasons(), ())
        self.assertEqual(
            self.reasons((0, 254, 5), (1, 255, 6), (2, 0, 7), (3, 1, 8)),
            (),
        )

    def test_long_solve(self) -> None:
        """The counter may go around several times."""
        self.assertEqual(
            self.reasons(*((i, i % 256, i) for i in range(700))), (),
        )

    def test_missing_move(self) -> None:
        """A serial nobody reported is a gap, on both sides of zero."""
        self.assertEqual(
            self.reasons((0, 10, None), (1, 12, None)),
            (Reason.SERIAL_GAP,),
        )
        self.assertEqual(
            self.reasons((0, 254, None), (1, 0, None)),
            (Reason.SERIAL_GAP,),
        )

    def test_recovered_move(self) -> None:
        """A move the cube reports after the fact fills the gap."""
        self.assertEqual(
            self.reasons((0, 254, None), (1, 0, None), (1, 255, None)), (),
        )
        self.assertEqual(
            self.reasons((0, 0, None), (1, 255, None), (1, 1, None)), (),
        )

    def test_no_serial(self) -> None:
        """A cube that does not count is not suspected."""
        self.assertEqual(self.reasons((0, None, 0), (1, None, 1)), ())

    def test_clock_backwards(self) -> None:
        """Time only goes one way, two moves at once being possible."""
        self.assertEqual(self.reasons((5, 0, None), (5, 1, None)), ())
        self.assertEqual(
            self.reasons((5, 0, None), (4, 1, None)),
            (Reason.CLOCK_BACKWARDS,),
        )

    def test_late_batch(self) -> None:
        """A solve sent once done betrays itself, a hiccup does not."""
        span = LATE_THRESHOLD + 1

        self.assertEqual(
            self.reasons((0, 0, span), (span, 1, span)),
            (Reason.LATE_BATCH,),
        )
        self.assertEqual(
            self.reasons((0, 0, SECOND), (SECOND, 1, SECOND)), (),
        )


class TestResult(unittest.TestCase):
    """A result is stored the way a solve is."""

    def test_as_save(self) -> None:
        """The spelling survives the class reading session files."""
        result = Result(
            counter=3, time=2 * SECOND, flag='DNF', scramble='R U',
            moves=(
                RecordedMove("U'", 5 * MS),
                RecordedMove("R'", 5 * MS + 1_999_999),
            ),
            device='GAN',
        )
        data = result.as_save(1_700_000_000)

        self.assertEqual(data['moves'], "U'@0 R'@1")
        self.assertEqual(Solve(**data).as_save, data)

    def test_empty_fields_are_left_out(self) -> None:
        """A solve on the keyboard carries neither moves nor device."""
        self.assertEqual(
            Result(counter=1, time=5, flag='', scramble='R').as_save(9),
            {'date': 9, 'time': 5, 'scramble': 'R', 'timer': 'Term-Timer'},
        )
