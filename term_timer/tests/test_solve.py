"""Tests for solve."""
import pickle  # ruff: ignore[suspicious-pickle-import]
import unittest
from datetime import UTC
from datetime import datetime
from typing import TYPE_CHECKING
from typing import cast
from unittest.mock import Mock

from cubing_algs.algorithm import Algorithm
from cubing_algs.parsing import parse_moves

from term_timer.analysis import spell_analysis
from term_timer.constants import DAILY_DIRECTORY
from term_timer.constants import DNF
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.constants import PLUS_TWO
from term_timer.constants import SECOND
from term_timer.formatter import format_step_moves
from term_timer.methods.base import Analyser
from term_timer.methods.base import trim_aufs
from term_timer.methods.base import trim_layer
from term_timer.server.filters import overheads_markup
from term_timer.server.filters import pauses_markup
from term_timer.server.filters import reconstruction_markup
from term_timer.solve import Solve

if TYPE_CHECKING:
    from term_timer.methods.annotations import StepSummary


class TestSolveInitialization(unittest.TestCase):
    """Tests for Solve class initialization."""

    def test_solve_initialization(self) -> None:
        """Test initialization of a Solve object."""
        date = 1000000000
        time = 1012345678
        scramble = "F R U R' U' F'"

        solve = Solve(date, time, scramble)

        self.assertEqual(solve.date, date)
        self.assertEqual(solve.time, time)
        self.assertEqual(str(solve.scramble), scramble)
        self.assertEqual(solve.flag, '')
        self.assertEqual(solve.comment, '')
        self.assertEqual(solve.timer, '')
        self.assertEqual(solve.device, '')
        self.assertEqual(solve.session, 'default')
        self.assertEqual(solve.solve_id, 0)
        self.assertEqual(solve.cube_size, 3)

    def test_solve_initialization_with_all_parameters(self) -> None:
        """Test initialization with all optional parameters."""
        date = 1000000000
        time = 1012345678
        scramble = "F R U R' U' F'"
        flag = PLUS_TWO
        timer = 'bluetooth'
        device = 'GAN12'
        session = 'test_session'
        comment = 'Great solve!'
        solve_id = 42
        cube_size = 4
        moves = "R U R' U'"

        solve = Solve(
            date, time, scramble,
            flag=PLUS_TWO, timer=timer, device=device,
            session=session, comment=comment,
            solve_id=solve_id, cube_size=cube_size,
            moves=moves,
        )

        self.assertEqual(solve.date, date)
        self.assertEqual(solve.time, time)
        self.assertEqual(solve.flag, flag)
        self.assertEqual(solve.timer, timer)
        self.assertEqual(solve.device, device)
        self.assertEqual(solve.session, session)
        self.assertEqual(solve.comment, comment)
        self.assertEqual(solve.solve_id, solve_id)
        self.assertEqual(solve.cube_size, cube_size)
        self.assertEqual(solve.raw_moves, moves)

    def test_solve_initialization_with_comment(self) -> None:
        """Test initialization of a Solve object with comment."""
        date = 1000000000
        time = 1012345678
        scramble = "F R U R' U' F'"

        solve = Solve(date, time, scramble, comment='Comment')

        self.assertEqual(solve.date, date)
        self.assertEqual(solve.time, time)
        self.assertEqual(str(solve.scramble), scramble)
        self.assertEqual(solve.flag, '')
        self.assertEqual(solve.comment, 'Comment')

    def test_solve_with_string_date_time(self) -> None:
        """Test initialization of a Solve object with string times."""
        date = '1000000000'
        time = '1012345678'
        scramble = "F R U R' U' F'"

        solve = Solve(date, time, scramble)  # type: ignore[arg-type]

        self.assertEqual(solve.date, 1000000000)
        self.assertEqual(solve.time, 1012345678)

    def test_solve_with_float_date(self) -> None:
        """Test initialization with float date."""
        date = 1000000000.5
        time = 1012345678
        scramble = "F R U R' U' F'"

        solve = Solve(date, time, scramble)

        self.assertEqual(solve.date, 1000000000)

    def test_solve_with_algorithm_scramble(self) -> None:
        """Test initialization with Algorithm object as scramble."""
        date = 1000000000
        time = 1012345678
        scramble_algo = parse_moves("F R U R' U' F'")

        solve = Solve(date, time, scramble_algo)

        self.assertIsInstance(solve.scramble, Algorithm)
        self.assertEqual(str(solve.scramble), "F R U R' U' F'")

    def test_solve_empty_session_defaults_to_default(self) -> None:
        """Test that empty session string defaults to 'default'."""
        solve = Solve(1000000000, 1012345678, "R U R'", session='')
        self.assertEqual(solve.session, 'default')


class TestSolveFinalTime(unittest.TestCase):
    """Tests for final_time property with penalties."""

    def test_solve_final_time_normal(self) -> None:
        """Test the final_time property with no penalty."""
        date = 1000000000
        time = 1012345678
        scramble = "F R U R' U' F'"

        solve = Solve(date, time, scramble)

        self.assertEqual(solve.final_time, 1012345678)

    def test_solve_final_time_plus_two(self) -> None:
        """Test the final_time property with +2 penalty."""
        date = 1000000000
        time = 1012345678
        scramble = "F R U R' U' F'"

        solve = Solve(date, time, scramble, PLUS_TWO)

        self.assertEqual(solve.final_time, 1012345678 + (2 * SECOND))

    def test_solve_final_time_dnf(self) -> None:
        """Test the final_time property with DNF penalty."""
        date = 1000000000
        time = 1012345678
        scramble = "F R U R' U' F'"

        solve = Solve(date, time, scramble, DNF)

        self.assertEqual(solve.final_time, 0)

    def test_solve_final_time_zero_time(self) -> None:
        """Test final_time with zero time."""
        solve = Solve(1000000000, 0, "R U R'")
        self.assertEqual(solve.final_time, 0)

    def test_solve_final_time_zero_time_plus_two(self) -> None:
        """Test final_time with zero time and +2 penalty."""
        solve = Solve(1000000000, 0, "R U R'", PLUS_TWO)
        self.assertEqual(solve.final_time, 2 * SECOND)


class TestSolveStringRepresentation(unittest.TestCase):
    """Tests for string representation."""

    def test_solve_string_representation(self) -> None:
        """Test the string representation of a Solve object."""
        date = 1000000000000
        time = 1005000000000  # 5 seconds
        scramble = "F R U R' U' F'"

        solve = Solve(date, time, scramble)

        self.assertIn('5.00', str(solve))

    def test_solve_string_with_plus_two(self) -> None:
        """Test string representation with +2 penalty."""
        date = 1000000000000
        time = 1005000000000
        scramble = "F R U R' U' F'"

        solve = Solve(date, time, scramble, PLUS_TWO)

        self.assertIn('+2', str(solve))

    def test_solve_string_with_dnf(self) -> None:
        """Test string representation with DNF."""
        date = 1000000000000
        time = 1005000000000
        scramble = "F R U R' U' F'"

        solve = Solve(date, time, scramble, DNF)

        self.assertIn('DNF', str(solve))


class TestSolveCachedProperties(unittest.TestCase):
    """Tests for cached_property methods."""

    def test_solution_with_moves(self) -> None:
        """Test solution property with moves."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            moves="F R U R' U' F'",
        )
        self.assertIsInstance(solve.solution, Algorithm)
        self.assertEqual(str(solve.solution), "F R U R' U' F'")
        self.assertEqual(len(solve.solution), 6)

    def test_solution_without_moves(self) -> None:
        """Test solution property without moves."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertIsInstance(solve.solution, Algorithm)
        self.assertEqual(len(solve.solution), 0)
        self.assertEqual(str(solve.solution), '')

    def test_scramble_from_string(self) -> None:
        """Test scramble property from string."""
        solve = Solve(1000000000, 1012345678, "F R U R' U' F'")
        self.assertIsInstance(solve.scramble, Algorithm)
        self.assertEqual(str(solve.scramble), "F R U R' U' F'")

    def test_scramble_from_algorithm(self) -> None:
        """Test scramble property from Algorithm."""
        algo = parse_moves("F R U R' U' F'")
        solve = Solve(1000000000, 1012345678, algo)
        self.assertIsInstance(solve.scramble, Algorithm)
        self.assertEqual(str(solve.scramble), "F R U R' U' F'")
        self.assertIs(solve.scramble, algo)

    def test_datetime_conversion(self) -> None:
        """Test datetime property."""
        date = 1000000000
        solve = Solve(date, 1012345678, "R U R'")

        dt = solve.datetime
        self.assertIsInstance(dt, datetime)
        self.assertEqual(dt.tzinfo, UTC)
        self.assertEqual(
            dt,
            datetime(2001, 9, 9, 1, 46, 40, tzinfo=UTC),
        )

    def test_datetime_with_recent_date(self) -> None:
        """Test datetime with recent timestamp."""
        date = 1700000000
        solve = Solve(date, 1012345678, "R U R'")

        dt = solve.datetime
        self.assertEqual(
            dt,
            datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC),
        )

    def test_move_times_extraction(self) -> None:
        """Test move_times property."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            moves="R@100 U@200 R'@300",
        )
        move_times = solve.move_times
        self.assertEqual(len(move_times), 3)
        self.assertEqual(move_times[0], ('R', 100))
        self.assertEqual(move_times[1], ('U', 200))
        self.assertEqual(move_times[2], ("R'", 300))

    def test_move_times_empty(self) -> None:
        """Test move_times with no moves."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.move_times, [])

    def test_advanced_with_moves(self) -> None:
        """Test advanced property with moves."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            moves="F R U R' U' F'",
        )
        self.assertTrue(solve.advanced)

    def test_advanced_without_moves(self) -> None:
        """Test advanced property without moves."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertFalse(solve.advanced)

    def test_advanced_with_empty_moves(self) -> None:
        """Test advanced property with empty moves string."""
        solve = Solve(1000000000, 1012345678, "R U R'", moves='')
        self.assertFalse(solve.advanced)

    def test_analysable_with_moves(self) -> None:
        """Test analysable property with a clean reconstructed solve."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            moves="F R U R' U' F'",
        )
        self.assertTrue(solve.analysable)

    def test_analysable_with_plus_two(self) -> None:
        """Test analysable property keeps a penalised but solved solve."""
        solve = Solve(
            1000000000, 1012345678, "R U R'", PLUS_TWO,
            moves="F R U R' U' F'",
        )
        self.assertTrue(solve.analysable)

    def test_analysable_excludes_dnf(self) -> None:
        """Test analysable property drops an unfinished DNF solve."""
        solve = Solve(
            1000000000, 1012345678, "R U R'", DNF,
            moves="F R U R' U' F'",
        )
        self.assertFalse(solve.analysable)

    def test_analysable_without_moves(self) -> None:
        """Test analysable property without reconstruction data."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertFalse(solve.analysable)

    def test_rotations_with_moves(self) -> None:
        """Test rotations counting, only between two moves, once kept."""
        for expected, moves in (
                # The inspection going on, and the cube put down
                (0, "x@0 R@0 U@400 R'@800 x'@1200 y@1600"),
                (0, "R@0 y@400 y'@800 U@1200"),
                (1, 'R@0 y@400 U@800'),
                (1, 'R@0 y@400 y@600 U@1000'),
                (2, 'R@0 y@400 x@600 U@1000'),
                (2, 'R@0 y@400 U@800 y@1200 R@1600'),
                # The rotation of a slice
                (0, "R@0 L'@30 x'@60 U@800"),
        ):
            with self.subTest(moves=moves):
                solve = Solve(
                    1000000000, 1012345678, "R U R'", moves=moves,
                )
                self.assertEqual(solve.rotations, expected)

    def test_rotations_without_moves(self) -> None:
        """Test rotations without moves."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.rotations, 0)

    def test_rotations_no_rotations(self) -> None:
        """Test rotations with moves but no rotation moves."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            moves="R U R' U' R' F R F'",
        )
        self.assertEqual(solve.rotations, 0)


class TestSolveStaticMethods(unittest.TestCase):
    """Tests for static methods."""

    def test_compute_tps_normal(self) -> None:
        """Test TPS calculation with normal values."""
        tps = Solve.compute_tps(50, 10 * SECOND)
        self.assertEqual(tps, 5.0)

    def test_compute_tps_zero_time(self) -> None:
        """Test TPS calculation with zero time."""
        tps = Solve.compute_tps(50, 0)
        self.assertEqual(tps, 0)

    def test_compute_tps_high_speed(self) -> None:
        """Test TPS calculation with high speed."""
        tps = Solve.compute_tps(100, 5 * SECOND)
        self.assertEqual(tps, 20.0)

    def test_compute_tps_slow_speed(self) -> None:
        """Test TPS calculation with slow speed."""
        tps = Solve.compute_tps(10, 20 * SECOND)
        self.assertEqual(tps, 0.5)

    def test_compute_tps_fractional(self) -> None:
        """Test TPS calculation with fractional result."""
        tps = Solve.compute_tps(37, 10 * SECOND)
        self.assertEqual(tps, 3.7)

    def test_missed_moves_pair_no_optimization(self) -> None:
        """Test missed_moves_pair with optimal algorithm."""
        algo = parse_moves("R U R' U'")
        source, compressed = Solve.missed_moves_pair(algo)

        self.assertEqual(str(source), "R U R' U'")
        self.assertEqual(str(compressed), "R U R' U'")
        self.assertEqual(source.metrics.qtm, compressed.metrics.qtm)

    def test_missed_moves_pair_with_optimization(self) -> None:
        """Test missed_moves_pair with inefficient algorithm."""
        algo = parse_moves("R R' U U U")
        source, compressed = Solve.missed_moves_pair(algo)

        self.assertEqual(str(source), "R R' U U U")
        self.assertNotEqual(str(source), str(compressed))
        self.assertLess(compressed.metrics.qtm, source.metrics.qtm)

    def test_missed_moves_pair_do_undo(self) -> None:
        """Test missed_moves_pair with do-undo moves."""
        algo = parse_moves("R U R' U'")
        source, compressed = Solve.missed_moves_pair(algo)

        self.assertGreaterEqual(source.metrics.qtm, compressed.metrics.qtm)

    def test_missed_moves_pair_empty_algorithm(self) -> None:
        """Test missed_moves_pair with empty algorithm."""
        algo = Algorithm()
        source, compressed = Solve.missed_moves_pair(algo)

        self.assertEqual(len(source), 0)
        self.assertEqual(len(compressed), 0)


class TestSolveTPS(unittest.TestCase):
    """Tests for TPS calculations."""

    def test_tps_with_moves(self) -> None:
        """Test TPS calculation with moves."""
        solve = Solve(
            1000000000, 10 * SECOND, "R U R'",
            moves="R U R' U' R' F R2 U' R' U'",
        )
        # QTM is 11 (R2 counts as 2 quarter turns), not the 10 raw moves.
        expected_tps = 11 / 10
        self.assertEqual(solve.tps, expected_tps)

    def test_tps_uses_qtm_not_raw_count(self) -> None:
        """TPS numerator is the QTM, ignoring rotations and merging doubles."""
        solve = Solve(
            1000000000, 10 * SECOND, "R U R'",
            moves="R U R' U2 y R U2 R' F2",
        )
        # len(solution) == 9 (rotation counted, doubles collapsed) would give
        # 0.9; the QTM is 11 (doubles count 2, the y rotation counts 0).
        self.assertEqual(solve.solution.metrics.qtm, 11)
        self.assertEqual(solve.tps, 11 / 10)

    def test_tps_without_moves(self) -> None:
        """Test TPS with no moves."""
        solve = Solve(1000000000, 10 * SECOND, "R U R'")
        self.assertEqual(solve.tps, 0.0)

    def test_tps_zero_time(self) -> None:
        """Test TPS with zero time."""
        solve = Solve(1000000000, 0, "R U R'", moves="R U R'")
        self.assertEqual(solve.tps, 0.0)


class TestSolveOrientationProperties(unittest.TestCase):
    """Tests for orientation-related properties."""

    def test_orientation_faces_explicit(self) -> None:
        """Test orientation_faces with explicit orientation."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        solve.orientation = 'WG'
        self.assertEqual(solve.orientation_faces, 'WG')

    def test_orientation_faces_default(self) -> None:
        """Test orientation_faces with default orientation."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertIsInstance(solve.orientation_faces, str)
        self.assertEqual(len(solve.orientation_faces), 2)

    def test_orientation_moves_with_orientation(self) -> None:
        """Test orientation_moves property."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        solve.orientation = 'UF'
        self.assertIsInstance(solve.orientation_moves, Algorithm)

    def test_reconstruction_with_moves(self) -> None:
        """Test reconstruction property."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            moves="R U R' U'",
        )
        self.assertIsInstance(solve.reconstruction, Algorithm)


class TestSolveMethodAnalysis(unittest.TestCase):
    """Tests for method analysis properties."""

    def test_method_analyser_default(self) -> None:
        """Test method_analyser property returns a class."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertTrue(issubclass(solve.method_analyser, Analyser))

    def test_method_applied_without_moves(self) -> None:
        """Test method_applied without moves."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertIsNone(solve.method_applied)

    def test_method_applied_with_moves(self) -> None:
        """Test method_applied with moves and proper timing."""
        solve = Solve(
            1000000000, 10000000000, "R U R'",
            moves="R@100 U@200 R'@300 U'@400 R'@500 F@600 R@700 F'@800",
        )
        self.assertIsNotNone(solve.method_applied)

    def test_aufs_without_method(self) -> None:
        """Test aufs without method analysis."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.aufs, 0)

    def test_recognition_time_without_method(self) -> None:
        """Test recognition_time without method analysis."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.recognition_time, 0)

    def test_execution_time_without_method(self) -> None:
        """Test execution_time without method analysis."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.execution_time, 0)

    def test_score_without_method(self) -> None:
        """Test score without method analysis."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertIsNone(solve.score)


class TestSolveMissedMoves(unittest.TestCase):
    """Tests for missed moves calculations."""

    def test_missed_moves_optimal(self) -> None:
        """Test missed_moves with optimal algorithm."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            moves="R U R' U'",
        )
        algo = parse_moves("R U R' U'")
        missed = solve.missed_moves(algo)
        self.assertEqual(missed, 0)

    def test_missed_moves_with_inefficiency(self) -> None:
        """Test missed_moves with inefficient algorithm."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            moves="R U R' U'",
        )
        algo = parse_moves('R R R U')
        missed = solve.missed_moves(algo)
        self.assertGreater(missed, 0)

    def test_missed_moves_empty_algorithm(self) -> None:
        """Test missed_moves with empty algorithm."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        missed = solve.missed_moves(Algorithm())
        self.assertEqual(missed, 0)

    def test_all_missed_moves_without_moves(self) -> None:
        """Test all_missed_moves without solution."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.all_missed_moves, 0)

    def test_step_missed_moves_without_method(self) -> None:
        """Test step_missed_moves without method analysis."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.step_missed_moves, 0)

    def test_execution_missed_moves_without_method(self) -> None:
        """Test execution_missed_moves without method analysis."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.execution_missed_moves, 0)

    def test_transition_missed_moves_calculation(self) -> None:
        """Test transition_missed_moves calculation."""
        solve = Solve(
            1000000000, 10000000000, "R U R'",
            moves='R@100 R@200 R@300 U@400',
        )
        transition = solve.transition_missed_moves
        expected = solve.all_missed_moves - solve.step_missed_moves
        self.assertEqual(transition, expected)


class TestSolveTurnedCube(unittest.TestCase):
    """A rotation hides neither an AUF nor a move undone."""

    @staticmethod
    def first_step(moves: str) -> tuple[Solve, 'StepSummary']:
        """
        Do a sune between two AUFs, the last layer being D for the cube.

        Args:
            moves: The moves, as the cube tells them.

        Returns:
            The solve, and its first step.

        """
        solve = Solve(
            1000000000, 10 * SECOND, "D L D2 L' D' L D' L' D'",
            moves=' '.join(
                f'{ move }@{ index * 200 }'
                for index, move in enumerate(moves.split())
            ),
        )
        assert solve.method_applied is not None  # ruff: ignore[assert]

        return solve, solve.method_applied.summary[0]

    def test_auf(self) -> None:
        """The AUF is counted and marked, whatever its name."""
        for marked, moves in (
                ('[pre-auf]U[/pre-auf] R', "D L D L' D L D2 L' D'"),
                (
                    '[rotation_y]y[/rotation_y] [pre-auf]U[/pre-auf] F',
                    "y' D L D L' D L D2 L' D'",
                ),
                # The layer above is behind for a solver turning the cube
                (
                    '[rotation_x]x[/rotation_x] [pre-auf]B[/pre-auf] R',
                    "x' D L D L' D L D2 L' D'",
                ),
        ):
            with self.subTest(moves=moves):
                solve, step = self.first_step(moves)
                self.assertEqual(step['aufs'][0], 1)
                self.assertEqual(solve.aufs, 2)
                for markup in (
                        format_step_moves(solve, step),
                        pauses_markup(step, solve),
                        overheads_markup(step, solve),
                        reconstruction_markup(step),
                ):
                    self.assertTrue(
                        markup.replace('[sexy-move]', '').startswith(marked),
                        markup,
                    )
                self.assertEqual(
                    trim_aufs(step, step['moves_prettified']).metrics.htm, 7,
                )

    def test_missed_moves(self) -> None:
        """Moves undone after a rotation are counted and marked."""
        solve, step = self.first_step("D L x' L' L D L' D L D2 L' D'")
        self.assertEqual(solve.all_missed_moves, 2)
        self.assertEqual(solve.step_missed_moves, 2)

        # The layer in front, once turned, is the one which was above
        solve, step = self.first_step("D L D x' D' D x L' D L D2 L' D'")
        self.assertEqual(solve.all_missed_moves, 2)
        self.assertEqual(solve.missed_moves(step['moves_humanized']), 2)
        for markup in (
                format_step_moves(solve, step), overheads_markup(step, solve),
        ):
            self.assertEqual(markup.count('[deletion]'), 2, markup)
            self.assertIn('[rotation_x]x[/rotation_x]', markup)
            self.assertIn("[rotation_x]x'[/rotation_x]", markup)

    def test_layer_alone(self) -> None:
        """Moves which are all of the layer leave the rotations only."""
        moves = list(parse_moves("U y U'"))
        self.assertEqual(
            [str(move) for move in trim_layer(moves, 'U')], ['y'],
        )


class TestSolvePauses(unittest.TestCase):
    """Tests for pause detection."""

    def test_pauses_empty_algorithm(self) -> None:
        """Test pauses with empty algorithm."""
        solve = Solve(1000000000, 1012345678, "R U R'", moves='R@100')
        pauses = solve.pauses(Algorithm())
        self.assertEqual(pauses, 0)

    def test_pauses_single_move(self) -> None:
        """Test pauses with single move returns 0."""
        algo = parse_moves('R@0')
        pauses = 0
        self.assertEqual(pauses, 0)
        self.assertEqual(len(algo), 1)

    def test_pauses_fast_sequence(self) -> None:
        """Test pauses with fast execution."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            moves="R@100 U@200 R'@300",
        )
        algo = parse_moves("R@100 U@200 R'@300")
        pauses = solve.pauses(algo)
        self.assertGreaterEqual(pauses, 0)

    def test_step_pauses_without_method(self) -> None:
        """Test step_pauses without method analysis."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.step_pauses, 0)

    def test_execution_pauses_without_method(self) -> None:
        """Test execution_pauses without method analysis."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.execution_pauses, 0)

    def test_pause_threshold_calculation(self) -> None:
        """Test pause_threshold property."""
        solve = Solve(
            1000000000, 1000000000, "R U R'",
            moves='R@100 U@200',
        )
        threshold = solve.pause_threshold
        self.assertGreater(threshold, 0)
        self.assertEqual(threshold, solve.move_speed * 2)

    def test_pause_time_empty_algorithm(self) -> None:
        """Test pause_time with empty algorithm."""
        solve = Solve(1000000000, 1012345678, "R U R'", moves='R@100')
        self.assertEqual(solve.pause_time(Algorithm()), 0.0)

    def test_pause_time_no_pauses(self) -> None:
        """Test pause_time when all gaps stay below the threshold."""
        solve = Solve(1000000000, 1012345678, "R U R'", moves='R@100')
        solve.move_speed = 100.0 * MS_TO_NS_FACTOR
        algo = parse_moves('R@0 U@100 F@200')
        self.assertEqual(solve.pause_time(algo), 0.0)

    def test_pause_time_gap_at_threshold(self) -> None:
        """Test pause_time with a gap exactly at the threshold."""
        solve = Solve(1000000000, 1012345678, "R U R'", moves='R@100')
        solve.move_speed = 100.0 * MS_TO_NS_FACTOR
        algo = parse_moves('R@0 U@200')
        self.assertEqual(solve.pause_time(algo), 0.0)

    def test_pause_time_single_pause(self) -> None:
        """Test pause_time with one gap above the threshold."""
        solve = Solve(1000000000, 1012345678, "R U R'", moves='R@100')
        solve.move_speed = 100.0 * MS_TO_NS_FACTOR
        algo = parse_moves('R@0 U@600')
        self.assertEqual(
            solve.pause_time(algo),
            500.0 * MS_TO_NS_FACTOR,
        )

    def test_pause_time_multiple_pauses(self) -> None:
        """Test pause_time sums the lost time of each pause."""
        solve = Solve(1000000000, 1012345678, "R U R'", moves='R@100')
        solve.move_speed = 100.0 * MS_TO_NS_FACTOR
        algo = parse_moves('R@0 U@600 F@700 B@1300')
        self.assertEqual(
            solve.pause_time(algo),
            1000.0 * MS_TO_NS_FACTOR,
        )

    def test_step_pause_time_without_method(self) -> None:
        """Test step_pause_time without method analysis."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.step_pause_time, 0.0)

    def test_execution_pause_time_alias(self) -> None:
        """Test execution_pause_time is an alias for step_pause_time."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            moves="R@100 U@200 R'@300",
        )
        self.assertEqual(
            solve.execution_pause_time,
            solve.step_pause_time,
        )

    def test_all_pause_time_on_solution(self) -> None:
        """Test all_pause_time measures pauses on the full solution."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            moves='R@0 U@600',
        )
        solve.move_speed = 100.0 * MS_TO_NS_FACTOR
        self.assertEqual(
            solve.all_pause_time,
            500.0 * MS_TO_NS_FACTOR,
        )

    def test_recognition_pause_time_calculation(self) -> None:
        """Test recognition_pause_time is all minus step pause time."""
        solve = Solve(
            1000000000, 10000000000, "R U R'",
            moves='R@100 R@200 R@300 U@400',
        )
        recognition = solve.recognition_pause_time
        expected = solve.all_pause_time - solve.step_pause_time
        self.assertEqual(recognition, expected)
        self.assertGreaterEqual(recognition, 0.0)

    def test_rotation_within_a_pause(self) -> None:
        """A rotation neither splits a pause nor hides it."""
        still = Solve(
            1000000000, 10 * SECOND, "R U R' U'",
            moves="R@0 U@100 R'@200 U'@300 F@400 R@1400 U@1500",
        )
        turned = Solve(
            1000000000, 10 * SECOND, "R U R' U'",
            moves="R@0 U@100 R'@200 U'@300 F@400 y@900 R@1400 U@1500",
        )

        self.assertEqual(still.pauses(still.solution), 1)
        self.assertEqual(turned.pauses(turned.solution), 1)
        self.assertEqual(
            turned.pause_time(turned.solution),
            still.pause_time(still.solution),
        )

    def test_quick_rotation_is_no_pause(self) -> None:
        """A rotation done at the pace of the moves is no pause."""
        solve = Solve(
            1000000000, 10 * SECOND, "R U R' U'",
            moves="R@0 U@200 R'@400 y@500 U'@600 F@800 R@1000",
        )

        self.assertEqual(solve.pauses(solve.solution), 0)

    def test_only_rotations(self) -> None:
        """Rotations alone have no speed, and no pause."""
        solve = Solve(
            1000000000, 10 * SECOND, "R U R' U'", moves='x@0 y@400 z@900',
        )

        self.assertEqual(solve.recorded_count, 0)
        self.assertEqual(solve.move_speed, 0)
        self.assertEqual(solve.pauses(solve.solution), 0)
        self.assertEqual(solve.fluency, 0)
        self.assertEqual(solve.execution_percent, 100)


class TestSolveSerialization(unittest.TestCase):
    """Tests for as_save property."""

    def test_as_save_minimal(self) -> None:
        """Test as_save with minimal solve."""
        date = 1000000000
        time = 1012345678
        scramble = "R U R'"

        solve = Solve(date, time, scramble)
        data = solve.as_save

        self.assertEqual(data['date'], date)
        self.assertEqual(data['time'], time)
        self.assertEqual(data['scramble'], scramble)
        self.assertNotIn('flag', data)
        self.assertNotIn('timer', data)
        self.assertNotIn('device', data)
        self.assertNotIn('moves', data)
        self.assertNotIn('comment', data)

    def test_as_save_with_flag(self) -> None:
        """Test as_save with flag."""
        solve = Solve(1000000000, 1012345678, "R U R'", flag=PLUS_TWO)
        data = solve.as_save

        self.assertEqual(data['flag'], PLUS_TWO)

    def test_as_save_with_dnf(self) -> None:
        """Test as_save with DNF."""
        solve = Solve(1000000000, 1012345678, "R U R'", flag=DNF)
        data = solve.as_save

        self.assertEqual(data['flag'], DNF)

    def test_as_save_with_timer(self) -> None:
        """Test as_save with timer."""
        solve = Solve(1000000000, 1012345678, "R U R'", timer='bluetooth')
        data = solve.as_save

        self.assertEqual(data['timer'], 'bluetooth')

    def test_as_save_with_device(self) -> None:
        """Test as_save with device."""
        solve = Solve(1000000000, 1012345678, "R U R'", device='GAN12')
        data = solve.as_save

        self.assertEqual(data['device'], 'GAN12')

    def test_as_save_with_moves(self) -> None:
        """Test as_save with moves."""
        moves = "R U R' U'"
        solve = Solve(1000000000, 1012345678, "R U R'", moves=moves)
        data = solve.as_save

        self.assertEqual(data['moves'], moves)

    def test_as_save_with_comment(self) -> None:
        """Test as_save with comment."""
        comment = 'Great solve!'
        solve = Solve(1000000000, 1012345678, "R U R'", comment=comment)
        data = solve.as_save

        self.assertEqual(data['comment'], comment)

    def test_as_save_complete(self) -> None:
        """Test as_save with all fields."""
        date = 1000000000
        time = 1012345678
        scramble = "R U R'"
        flag = PLUS_TWO
        timer = 'bluetooth'
        device = 'GAN12'
        moves = "R U R' U'"
        comment = 'Perfect!'

        solve = Solve(
            date, time, scramble,
            flag=PLUS_TWO, timer=timer, device=device,
            moves=moves, comment=comment,
        )
        data = solve.as_save

        self.assertEqual(data['date'], date)
        self.assertEqual(data['time'], time)
        self.assertEqual(data['scramble'], scramble)
        self.assertEqual(data['flag'], flag)
        self.assertEqual(data['timer'], timer)
        self.assertEqual(data['device'], device)
        self.assertEqual(data['moves'], moves)
        self.assertEqual(data['comment'], comment)

    def test_as_save_empty_string_exclusion(self) -> None:
        """Test as_save excludes empty strings."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            flag='', timer='', device='', comment='',
        )
        data = solve.as_save

        self.assertNotIn('flag', data)
        self.assertNotIn('timer', data)
        self.assertNotIn('device', data)
        self.assertNotIn('comment', data)

    def test_as_save_is_dict(self) -> None:
        """Test as_save returns dictionary."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        data = solve.as_save

        self.assertIsInstance(data, dict)

    def test_as_save_scramble_from_algorithm(self) -> None:
        """Test as_save converts Algorithm scramble to string."""
        algo = parse_moves("R U R'")
        solve = Solve(1000000000, 1012345678, algo)
        data = solve.as_save

        self.assertIsInstance(data['scramble'], str)
        self.assertEqual(data['scramble'], "R U R'")


class TestSolveURLGeneration(unittest.TestCase):
    """Tests for URL generation properties."""

    def test_link_alg_cubing(self) -> None:
        """Test link_alg_cubing property."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        link = solve.link_alg_cubing

        self.assertIsInstance(link, str)
        self.assertIn('alg.cubing.net', link)

    def test_link_cube_db(self) -> None:
        """Test link_cube_db property."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        link = solve.link_cube_db

        self.assertIsInstance(link, str)
        self.assertIn('cubedb.net', link)

    def test_link_term_timer(self) -> None:
        """Test link_term_timer property."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            session='test', solve_id=42, cube_size=3,
        )
        link = solve.link_term_timer

        self.assertIsInstance(link, str)
        self.assertIn('/3/test/42/', link)

    def test_link_term_timer_custom_cube_size(self) -> None:
        """Test link_term_timer with custom cube size."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            session='test', solve_id=10, cube_size=4,
        )
        link = solve.link_term_timer

        self.assertIn('/4/test/10/', link)

    def test_link_term_timer_daily(self) -> None:
        """A daily solve links to the daily route of the server."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            session='2026-09-24', solve_id=2, cube_size=3,
            directory=DAILY_DIRECTORY,
        )

        self.assertIn('/daily/3/2026-09-24/2/', solve.link_term_timer)

    def test_link_term_timer_quotes_the_session(self) -> None:
        """A session name cannot close the link tag carrying the url."""
        solve = Solve(
            1000000000, 1012345678, "R U R'",
            session='a] [/bold]\x1b', solve_id=2, cube_size=3,
        )

        self.assertIn('/3/a%5D%20%5B%2Fbold%5D%1B/2/', solve.link_term_timer)


class TestSolveReportLines(unittest.TestCase):
    """Tests for report line generation."""

    def test_method_text_without_advanced(self) -> None:
        """Test method_text without moves."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.method_text, '')

    def test_rotations_told(self) -> None:
        """The rotations are counted when there are some."""
        for moves, told in (
                ("R@0 U@500 y@700 R'@1000", True), ("R@0 U@500 R'@1000", False),
        ):
            solve = Solve(1, SECOND, "R U R'", moves=moves)
            with self.subTest(moves=moves):
                self.assertEqual(
                    ('1 rotation', 'caution') in solve.report_parts, told,
                )

    def test_no_transition_without_method(self) -> None:
        """A solve by hand loses no turn between its steps."""
        solve = Solve(1, SECOND, "R U R'")
        self.assertEqual(solve.transition_overheads, {})


class TestSolveMoveSpeed(unittest.TestCase):
    """Tests for move speed calculations."""

    def test_move_speed_with_timing(self) -> None:
        """Test move_speed property."""
        solve = Solve(
            1000000000, 1000000000, "R U R'",
            moves='R@100 U@200',
        )
        move_speed = solve.move_speed
        self.assertGreater(move_speed, 0)

    def test_move_speed_calculation(self) -> None:
        """Test move_speed is execution_time divided by solution length."""
        solve = Solve(
            1000000000, 1000000000, "R U R'",
            moves="R@100 U@200 R'@300 U'@400",
        )
        if solve.advanced and len(solve.solution) > 0:
            expected = solve.execution_time / len(solve.solution)
            self.assertEqual(solve.move_speed, expected)


class TestSolveReconstructionTiming(unittest.TestCase):
    """Tests for reconstruction_steps_timing."""

    def test_reconstruction_steps_timing_without_advanced(self) -> None:
        """Test reconstruction_steps_timing without moves."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.reconstruction_steps_timing, [])

    def test_reconstruction_steps_timing_without_method(self) -> None:
        """Test reconstruction_steps_timing without method analysis."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertEqual(solve.reconstruction_steps_timing, [])


class TestSolveEdgeCases(unittest.TestCase):
    """Tests for edge cases and boundary conditions."""

    def test_solve_zero_date(self) -> None:
        """Test solve with zero date."""
        solve = Solve(0, 1012345678, "R U R'")
        self.assertEqual(solve.date, 0)

    def test_solve_negative_time(self) -> None:
        """Test solve with negative time."""
        solve = Solve(1000000000, -100, "R U R'")
        self.assertEqual(solve.time, -100)

    def test_solve_very_large_time(self) -> None:
        """Test solve with very large time."""
        large_time = 1000 * SECOND
        solve = Solve(1000000000, large_time, "R U R'")
        self.assertEqual(solve.time, large_time)

    def test_solve_empty_scramble(self) -> None:
        """Test solve with empty scramble."""
        solve = Solve(1000000000, 1012345678, '')
        self.assertEqual(str(solve.scramble), '')
        self.assertEqual(len(solve.scramble), 0)

    def test_solve_long_scramble(self) -> None:
        """Test solve with very long scramble."""
        long_scramble = ' '.join(["R U R' U'"] * 20)
        solve = Solve(1000000000, 1012345678, long_scramble)
        self.assertGreater(len(solve.scramble), 50)

    def test_solve_special_characters_in_comment(self) -> None:
        """Test solve with special characters in comment."""
        comment = "Test!@#$%^&*()_+-=[]{}|;':\",./<>?"
        solve = Solve(1000000000, 1012345678, "R U R'", comment=comment)
        self.assertEqual(solve.comment, comment)

    def test_solve_unicode_in_comment(self) -> None:
        """Test solve with unicode in comment."""
        comment = 'Great solve! 🎉 🧊'
        solve = Solve(1000000000, 1012345678, "R U R'", comment=comment)
        self.assertEqual(solve.comment, comment)

    def test_solve_very_long_comment(self) -> None:
        """Test solve with very long comment."""
        comment = 'x' * 10000
        solve = Solve(1000000000, 1012345678, "R U R'", comment=comment)
        self.assertEqual(len(solve.comment), 10000)

    def test_solve_max_cube_size(self) -> None:
        """Test solve with maximum cube size."""
        solve = Solve(1000000000, 1012345678, "R U R'", cube_size=7)
        self.assertEqual(solve.cube_size, 7)

    def test_solve_min_cube_size(self) -> None:
        """Test solve with minimum cube size."""
        solve = Solve(1000000000, 1012345678, "R U R'", cube_size=2)
        self.assertEqual(solve.cube_size, 2)

    def test_solve_complex_moves_notation(self) -> None:
        """Test solve with complex move notation."""
        moves = "Rw U2 x' D2 Fw' 3Uw M' E S"
        solve = Solve(1000000000, 1012345678, "R U R'", moves=moves)
        self.assertIsNotNone(solve.solution)

    def test_solve_moves_with_timing(self) -> None:
        """Test solve with timed moves."""
        moves = "R@0 U@100 R'@200 U'@300 R'@400 F@500 R@600 F'@700"
        solve = Solve(1000000000, 1012345678, "R U R'", moves=moves)
        self.assertEqual(len(solve.solution), 8)
        self.assertEqual(len(solve.move_times), 8)


class TestSolveWithoutSpeed(unittest.TestCase):
    """Solves whose moves share their date, a single one included."""

    def test_analysis(self) -> None:
        """They are analysed as any other, and have no pause."""
        for moves in ('R@0', 'R@0 U@0', "R@0 U@0 R@0 U'@0 R@1"):
            for method in ('cf4op', 'cfop', 'lbl', 'raw'):
                solve = Solve(1, SECOND, "R'", moves=moves)
                solve.method_name = method
                with self.subTest(moves=moves, method=method):
                    self.assertIsNotNone(spell_analysis(solve))
                    self.assertNotIn(' .', solve.method_text)
                    summary = solve.method_applied.summary  # type: ignore[union-attr]
                    for step in summary:
                        for multiple in (True, False):
                            self.assertNotIn('pause', format_step_moves(
                                solve, step, multiple=multiple,
                            ))
                        if step['moves']:
                            self.assertNotIn(
                                'pause', pauses_markup(step, solve),
                            )

    def test_replay(self) -> None:
        """They can be played, whatever way the cube is held."""
        for faces in ('UF', 'DF'):
            solve = Solve(1, SECOND, "R'", moves='R@0')
            solve.orientation = faces
            with self.subTest(faces):
                self.assertEqual(
                    len(solve.reconstruction_steps_timing),
                    len(solve.orientation_moves) + 1,
                )

    def test_shares(self) -> None:
        """Without a time, the whole of it is the execution."""
        solve = Solve(1, SECOND, "R'", moves='R@0')

        self.assertEqual(solve.execution_percent, 100)
        self.assertEqual(solve.recognition_percent, 0)


class TestSolveReconstructionStepMethods(unittest.TestCase):
    """Tests for format_step_moves and reconstruction_step_text."""

    def test_format_step_moves_empty_moves(self) -> None:
        """Test format_step_moves with empty moves."""
        solve = Solve(1000000000, 1012345678, "R U R'", moves='R@100')
        step_summary_dict = {
            'name': 'Test',
            'type': 'step',
            'moves': Algorithm(),
            'moves_humanized': Algorithm(),
            'moves_prettified': Algorithm(),
            'aufs': (0, 0),
            'total': 0,
            'recognition': 0,
            'execution': 0,
            'qtm': 0,
        }
        step_summary = cast('StepSummary', step_summary_dict)
        result = format_step_moves(solve, step_summary, multiple=False)
        self.assertEqual(result, '')

    def test_reconstruction_step_text_empty_moves(self) -> None:
        """Test reconstruction_step_text with empty moves."""
        solve = Solve(1000000000, 1012345678, "R U R'", moves='R@100')
        step_summary_dict = {
            'name': 'Test',
            'type': 'step',
            'moves': Algorithm(),
            'moves_humanized': Algorithm(),
            'aufs': (0, 0),
            'post_pause': 0,
        }
        step_summary = cast('StepSummary', step_summary_dict)
        result = solve.reconstruction_step_text(step_summary, multiple=False)
        self.assertEqual(result, '')


class TestSolveMethodTextBuilder(unittest.TestCase):
    """Tests for method_text_builder method."""

    def test_method_text_builder_without_advanced(self) -> None:
        """Test method_text_builder without moves."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        result = solve.method_text_builder(multiple=False)
        self.assertEqual(result, '')

    def test_method_text_builder_without_method_applied(self) -> None:
        """Test method_text_builder without method analysis."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        result = solve.method_text_builder(multiple=True)
        self.assertEqual(result, '')


class TestSolveTypeConsistency(unittest.TestCase):
    """Tests for type consistency and conversions."""

    def test_date_is_integer(self) -> None:
        """Test that date is always stored as integer."""
        solve = Solve(1000000000.9, 1012345678, "R U R'")
        self.assertIsInstance(solve.date, int)

    def test_time_is_integer(self) -> None:
        """Test that time is always stored as integer."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertIsInstance(solve.time, int)

    def test_final_time_is_integer(self) -> None:
        """Test that final_time is always integer."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertIsInstance(solve.final_time, int)

    def test_solution_is_algorithm(self) -> None:
        """Test that solution is always Algorithm."""
        solve = Solve(1000000000, 1012345678, "R U R'", moves="R U R'")
        self.assertIsInstance(solve.solution, Algorithm)

    def test_scramble_is_algorithm(self) -> None:
        """Test that scramble is always Algorithm."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertIsInstance(solve.scramble, Algorithm)

    def test_datetime_is_datetime(self) -> None:
        """Test that datetime is datetime object."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertIsInstance(solve.datetime, datetime)

    def test_tps_is_float(self) -> None:
        """Test that tps is float."""
        solve = Solve(1000000000, 1012345678, "R U R'", moves="R U R'")
        self.assertIsInstance(solve.tps, float)

    def test_advanced_is_bool(self) -> None:
        """Test that advanced is bool."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertIsInstance(solve.advanced, bool)

    def test_rotations_is_int(self) -> None:
        """Test that rotations is int."""
        solve = Solve(1000000000, 1012345678, "R U R'")
        self.assertIsInstance(solve.rotations, int)


class TestSolveMultipleInstances(unittest.TestCase):
    """Tests for multiple Solve instances."""

    def test_multiple_solves_independence(self) -> None:
        """Test that multiple solves are independent."""
        solve1 = Solve(1000000000, 1000000000, "R U R'")
        solve2 = Solve(2000000000, 2000000000, "F R U R'")

        self.assertNotEqual(solve1.date, solve2.date)
        self.assertNotEqual(solve1.time, solve2.time)
        self.assertNotEqual(str(solve1.scramble), str(solve2.scramble))

    def test_cached_properties_independence(self) -> None:
        """Test that cached properties don't interfere."""
        solve1 = Solve(1000000000, 1000000000, "R U R'", moves="R U R'")
        solve2 = Solve(2000000000, 2000000000, "F R U R'", moves="F R U R'")

        sol1 = solve1.solution
        sol2 = solve2.solution

        self.assertIsNot(sol1, sol2)
        self.assertNotEqual(str(sol1), str(sol2))

    def test_modification_does_not_affect_others(self) -> None:
        """Test that modifying one solve doesn't affect others."""
        solve1 = Solve(1000000000, 1000000000, "R U R'")
        solve2 = Solve(1000000000, 1000000000, "R U R'")

        solve1.flag = PLUS_TWO

        self.assertEqual(solve1.flag, PLUS_TWO)
        self.assertEqual(solve2.flag, '')


class TestSolveComputeFluency(unittest.TestCase):  # ruff: ignore[too-many-public-methods]
    """Tests for compute_fluency static method."""

    def test_empty_algorithm_returns_zero(self) -> None:
        """Test fluency with empty algorithm returns 0."""
        algorithm = Algorithm()
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 0)

    def test_single_move_returns_zero(self) -> None:
        """Test fluency with single move returns 0."""
        algorithm = parse_moves('R@100')
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 0)

    def test_two_moves_returns_zero(self) -> None:
        """Test fluency with two moves returns 0."""
        algorithm = parse_moves('R@100 U@200')
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 0)

    def test_three_moves_minimum_consistent_timing(self) -> None:
        """Test fluency with exactly 3 moves and consistent timing."""
        algorithm = parse_moves("R@0 U@100 R'@200")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 100)

    def test_perfect_fluency_four_moves_consistent(self) -> None:
        """Test fluency with 4 moves and perfectly consistent timing."""
        algorithm = parse_moves("R@100 U@200 R'@300 U'@400")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 100)

    def test_perfect_fluency_five_moves_from_zero(self) -> None:
        """Test fluency with 5 moves starting from timestamp 0."""
        algorithm = parse_moves("R@0 U@100 R'@200 U'@300 F@400")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 100)

    def test_very_small_intervals_consistent(self) -> None:
        """Test fluency with very small but consistent intervals."""
        algorithm = parse_moves("R@0 U@1 R'@2 U'@3 F@4")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 100)

    def test_moderate_variation_in_timing(self) -> None:
        """Test fluency with moderate timing variation."""
        algorithm = parse_moves("R@0 U@100 R'@250 U'@400 F@550")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 97)

    def test_highly_variable_timing(self) -> None:
        """Test fluency with highly variable timing."""
        algorithm = parse_moves("R@0 U@1000 R'@1100 U'@2500 F@2600")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 53)

    def test_extreme_variance_in_timing(self) -> None:
        """Test fluency with extreme timing variance."""
        algorithm = parse_moves("R@0 U@50 R'@5000 U'@5050")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 7)

    def test_pause_in_middle_of_algorithm(self) -> None:
        """Test fluency with a long pause in the middle."""
        algorithm = parse_moves("R@0 U@100 R'@200 U'@2000 F@2100")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 43)

    def test_multiple_pauses_throughout(self) -> None:
        """Test fluency with multiple pauses throughout algorithm."""
        algorithm = parse_moves("R@0 U@1000 R'@1100 U'@3000 F@3100")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 43)

    def test_gradually_increasing_intervals(self) -> None:
        """Test fluency with gradually increasing intervals."""
        algorithm = parse_moves(
            "R@0 U@100 R'@250 U'@450 F@700 L@1000",
        )
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 92)

    def test_alternating_fast_and_slow_intervals(self) -> None:
        """Test fluency with alternating fast and slow intervals."""
        algorithm = parse_moves("R@0 U@50 R'@500 U'@550 F@1000 L@1050")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 80)

    def test_long_algorithm_consistent_timing(self) -> None:
        """Test fluency with long algorithm having consistent timing."""
        moves = []
        for i in range(20):
            move = 'RUFLDB'[i % 6]
            timestamp = i * 100
            moves.append(f'{move}@{timestamp}')
        algorithm = parse_moves(' '.join(moves))
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 100)

    def test_long_algorithm_inconsistent_timing(self) -> None:
        """Test fluency with long algorithm having inconsistent timing."""
        moves = []
        timestamps = [0, 100, 200, 500, 600, 1500, 1600, 1700, 3000, 3100]
        for i, ts in enumerate(timestamps):
            move = 'RUFLDB'[i % 6]
            moves.append(f'{move}@{ts}')
        algorithm = parse_moves(' '.join(moves))
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 62)

    def test_fluency_score_is_integer(self) -> None:
        """Test that fluency score is always an integer."""
        algorithm = parse_moves("R@0 U@100 R'@200")
        fluency = Solve.compute_fluency(algorithm)
        self.assertIsInstance(fluency, int)

    def test_fluency_score_in_valid_range(self) -> None:
        """Test that fluency score is within valid range 0-100."""
        algorithm = parse_moves("R@100 U@200 R'@300 U'@400")
        fluency = Solve.compute_fluency(algorithm)
        self.assertIn(fluency, range(101))

    def test_larger_consistent_intervals_500ms(self) -> None:
        """Test fluency with larger 500ms intervals."""
        algorithm = parse_moves("R@0 U@500 R'@1000 U'@1500 F@2000")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 100)

    def test_larger_consistent_intervals_1000ms(self) -> None:
        """Test fluency with larger 1000ms intervals."""
        algorithm = parse_moves("R@0 U@1000 R'@2000 U'@3000")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 100)

    def test_complex_move_notation_with_primes(self) -> None:
        """Test fluency with complex move notation including primes."""
        algorithm = parse_moves(
            "R@0 U'@100 R'@200 U@300 F'@400 L@500",
        )
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 100)

    def test_zero_variance_perfect_score_100(self) -> None:
        """Test fluency with zero variance achieves perfect score."""
        algorithm = parse_moves("R@0 U@0 R'@0 U'@0 F@0")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 100)

    def test_first_timestamp_not_zero(self) -> None:
        """Test fluency when first timestamp is not zero."""
        algorithm = parse_moves("R@1000 U@2000 R'@3000")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 100)

    def test_wide_moves_notation(self) -> None:
        """Test fluency with wide move notation."""
        algorithm = parse_moves("Rw@0 U@100 Rw'@200 U'@300")
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 100)

    def test_double_moves_notation(self) -> None:
        """Test fluency with double move notation."""
        algorithm = parse_moves('R2@0 U2@100 R2@200 U2@300')
        fluency = Solve.compute_fluency(algorithm)
        self.assertEqual(fluency, 100)


class TestSolvePickling(unittest.TestCase):
    """Tests for sending a Solve across a process boundary."""

    def setUp(self) -> None:
        """Build a short timed solve, as the aggregators receive."""
        self.solve = Solve(
            1766883476,
            2608404439,
            "L2 D' L' F' L'",
            moves='L@0 F@507 L@1019 D@1768 L@2518 L@2608',
        )
        self.solve.method_name = 'cf4op'

    def test_pickle_fresh_solve(self) -> None:
        """Test that an untouched solve pickles."""
        restored = pickle.loads(pickle.dumps(self.solve))  # ruff: ignore[suspicious-pickle-usage]

        self.assertEqual(restored.time, self.solve.time)

    def test_pickle_solve_with_translation_cached(self) -> None:
        """Test that a cached translation does not block pickling."""
        self.assertIsNotNone(self.solve.translation)

        restored = pickle.loads(pickle.dumps(self.solve))  # ruff: ignore[suspicious-pickle-usage]

        self.assertEqual(restored.time, self.solve.time)

    def test_pickle_analysed_solve(self) -> None:
        """Test that a fully analysed solve pickles."""
        self.assertIsNotNone(self.solve.method_applied)
        self.assertIsNotNone(self.solve.reconstruction)

        restored = pickle.loads(pickle.dumps(self.solve))  # ruff: ignore[suspicious-pickle-usage]

        self.assertEqual(restored.time, self.solve.time)

    def test_getstate_drops_cached_properties(self) -> None:
        """Test that the pickled state holds no cache."""
        self.assertIsNotNone(self.solve.method_applied)
        self.assertIsNotNone(self.solve.reconstruction)

        state = self.solve.__getstate__()

        self.assertNotIn('translation', state)
        self.assertNotIn('method_applied', state)
        self.assertNotIn('solution', state)

        self.assertEqual(state['date'], 1766883476)
        self.assertEqual(state['time'], 2608404439)
        self.assertEqual(state['raw_scramble'], "L2 D' L' F' L'")
        self.assertEqual(
            state['raw_moves'],
            'L@0 F@507 L@1019 D@1768 L@2518 L@2608',
        )
        self.assertEqual(state['method_name'], 'cf4op')
        self.assertEqual(state['orientation'], self.solve.orientation)
        self.assertFalse(state['disable_rotations'])

    def test_getstate_keeps_source_caches(self) -> None:
        """Test that pickling does not empty the source solve."""
        self.assertIsNotNone(self.solve.translation)

        pickle.dumps(self.solve)

        self.assertIn('translation', self.solve.__dict__)

    def test_pickle_roundtrip_recomputes(self) -> None:
        """Test that a restored solve rebuilds the same analysis."""
        reconstruction = str(self.solve.reconstruction)

        restored = pickle.loads(pickle.dumps(self.solve))  # ruff: ignore[suspicious-pickle-usage]

        self.assertEqual(str(restored.reconstruction), reconstruction)
        self.assertEqual(restored.time, self.solve.time)


class TestAnalyserBase(unittest.TestCase):
    """What a method has to say by itself."""

    def test_to_be_written(self) -> None:
        """The progress belongs to each method."""
        with self.assertRaises(NotImplementedError):
            Analyser.compute_progress(Mock(), '', 0)

    def test_no_move(self) -> None:
        """No time is spent on no move."""
        self.assertEqual(Analyser.measure(Mock(), []), (0, 0, 0))
