"""Tests for ghost racing mode."""
import asyncio
import io
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from rich.console import Console as RichConsole
from rich.theme import Theme

from term_timer.arguments import get_parser
from term_timer.client import review as review_mod
from term_timer.client.consultation import ConsultationError
from term_timer.formatter import format_ghost_delta
from term_timer.in_out import scramble_to_key
from term_timer.interface import stats as stats_mod
from term_timer.interface.console import theme as console_theme
from term_timer.interface.design.screen import Screen
from term_timer.interface.sounds import STEP_AHEAD_FUNDAMENTAL
from term_timer.interface.sounds import STEP_BEHIND_FUNDAMENTAL
from term_timer.interface.sounds import SoundPlayer
from term_timer.interface.stopwatch import StopWatch
from term_timer.interface.terminal import Terminal
from term_timer.methods import get_method_analyser
from term_timer.methods.annotations import TrackedStep
from term_timer.protocol.frames import ErrorCode
from term_timer.scripts.commands import ghost as ghost_mod
from term_timer.solve import Solve
from term_timer.tests.consultation import DirectConsultation
from term_timer.tests.terminal import Watched
from term_timer.tests.writing import save_solves

SHORT_SCRAMBLE = "L2 D' L' F' L'"
SHORT_MOVES = 'L@0 F@507 L@1019 D@1768 L@2518 L@2608'


def make_solve(  # ruff: ignore[too-many-parameters]
        date: int = 1766883476,
        time: int = 2608404439,
        scramble: str = SHORT_SCRAMBLE,
        moves: str | None = SHORT_MOVES,
        *,
        method: str = 'cfop',
        flag: str = '',
) -> Solve:
    """
    Build a Solve fixture with a reconstruction.

    Returns:
        A configured Solve instance.

    """
    solve = Solve(date, time, scramble, moves=moves, flag=flag)  # type: ignore[arg-type]
    solve.method_name = method
    solve.orientation = 'auto'
    return solve


def build_groups(method: str) -> tuple[tuple[TrackedStep, ...], ...]:
    """
    Build the tracked step groups the live stopwatch would use.

    Returns:
        The groups for the given method.

    """
    cls = get_method_analyser(method)
    return cls.step_groups or tuple(
        (TrackedStep(name, None),)
        for name in cls.step_list
    )


class GhostStopWatch(StopWatch, Terminal):
    """Minimal StopWatch harness with terminal helpers for rendering tests."""


class TestScrambleToKey(unittest.TestCase):
    """Tests for the scramble to file-key transform."""

    def test_digest_is_stable(self) -> None:
        """The same scramble always digests to the same key."""
        self.assertEqual(scramble_to_key("R U R' U'"), '2f3fdd2d60b6dcc9')

    def test_distinct_scrambles(self) -> None:
        """Two different scrambles map to two different keys."""
        self.assertNotEqual(
            scramble_to_key("R U R' U'"),
            scramble_to_key('R U F2 D'),
        )

    def test_spelling_does_not_fork_the_key(self) -> None:
        """Equivalent spellings of one scramble share a single key."""
        key = scramble_to_key("R U R' U'")

        self.assertEqual(scramble_to_key("R  U   R' U'"), key)
        self.assertEqual(scramble_to_key("R U F F' R' U'"), key)
        self.assertEqual(scramble_to_key("R U R' U' " * 7), key)
        self.assertEqual(scramble_to_key("R2' U"), scramble_to_key('R2 U'))

    def test_key_is_url_safe(self) -> None:
        """The key only contains safe characters."""
        key = scramble_to_key(SHORT_SCRAMBLE)
        self.assertEqual(key, '0f7c6017793f3cd3')

    def test_key_fits_a_filename(self) -> None:
        """A big cube scramble still yields a short, bounded key."""
        scramble = ' '.join(["3Rw'"] * 100)
        key = scramble_to_key(scramble, 7)

        self.assertEqual(len(key), 16)
        self.assertLess(len(f'7x7x7-{ key }.json'), 255)

    def test_cube_size_scopes_the_state(self) -> None:
        """One scramble read on two cube sizes gives two keys."""
        self.assertNotEqual(
            scramble_to_key(SHORT_SCRAMBLE, 2),
            scramble_to_key(SHORT_SCRAMBLE, 3),
        )


class TestGhostSplits(unittest.TestCase):
    """Tests for Solve.ghost_splits extraction."""

    def test_cfop_splits_with_skips(self) -> None:
        """CFOP splits map every group; skips inherit the previous time."""
        solve = make_solve(method='cfop')
        splits = solve.ghost_splits(build_groups('cfop'))

        self.assertEqual(
            splits,
            (
                (1_768_000_000,),
                (1_768_000_000,),
                (1_768_000_000,),
                (2_608_000_000,),
            ),
        )

    def test_absent_tracked_step_is_omitted(self) -> None:
        """A tracked step the ghost never names is left out entirely."""
        solve = make_solve(method='cf4op')
        splits = solve.ghost_splits(build_groups('cf4op'))

        # This degenerate solve is an XXXXCross, so the tracked Cross and
        # per-pair F2L steps have no matching summary entry and their
        # groups stay empty. OLL is a real (skipped) summary step, so it
        # stays, inheriting the last known checkpoint (0, since Cross
        # could not be aligned).
        self.assertEqual(
            splits,
            ((), (), (0,), (2_608_000_000,)),
        )

    def test_group_splits_are_chronological(self) -> None:
        """Slots solved out of order are sorted into race positions."""
        solve = make_solve()
        groups = (
            (
                TrackedStep('F2L 1', 'F2L FR'),
                TrackedStep('F2L 2', 'F2L FL'),
            ),
        )
        summary = [
            {'name': 'F2L 1', 'times': [2000.0]},
            {'name': 'F2L 2', 'times': [1000.0]},
        ]
        # cached_property is a non-data descriptor: seeding the instance
        # dict swaps the analysis without running it.
        solve.__dict__['method_applied'] = SimpleNamespace(summary=summary)

        self.assertEqual(
            solve.ghost_splits(groups),
            ((1_000_000_000, 2_000_000_000),),
        )

    def test_no_reconstruction_returns_empty(self) -> None:
        """A solve without moves yields no splits."""
        solve = make_solve(moves=None)
        self.assertEqual(solve.ghost_splits(build_groups('cfop')), ())


class TestFormatGhostDelta(unittest.TestCase):
    """Tests for the ghost delta formatter."""

    def test_behind_is_red_down(self) -> None:
        """A positive delta renders a red down arrow with a plus sign."""
        self.assertEqual(
            format_ghost_delta(390_000_000),
            '[red]▼  +0.39[/red]',
        )

    def test_ahead_is_green_up(self) -> None:
        """A negative delta renders a green up arrow with a minus sign."""
        self.assertEqual(
            format_ghost_delta(-390_000_000),
            '[green]▲  -0.39[/green]',
        )

    def test_tie_counts_as_ahead(self) -> None:
        """A zero delta renders as ahead."""
        self.assertEqual(
            format_ghost_delta(0),
            '[green]▲   0.00[/green]',
        )

    def test_values_share_a_column(self) -> None:
        """Deltas of different magnitudes render on the same width."""
        self.assertEqual(
            len(format_ghost_delta(390_000_000).replace('red', '')),
            len(format_ghost_delta(-13_180_000_000).replace('green', '')),
        )


class TestGhostSounds(unittest.TestCase):
    """Tests for the ahead/behind step sound variants."""

    def test_pitched_waves_differ_from_base(self) -> None:
        """Ahead is pitched above and behind below the neutral ting."""
        self.assertGreater(STEP_AHEAD_FUNDAMENTAL, 880.0)
        self.assertLess(STEP_BEHIND_FUNDAMENTAL, 880.0)

        base = SoundPlayer.generate_step_wave()
        ahead = SoundPlayer.generate_step_wave(STEP_AHEAD_FUNDAMENTAL)
        behind = SoundPlayer.generate_step_wave(STEP_BEHIND_FUNDAMENTAL)

        self.assertFalse((base == ahead).all())
        self.assertFalse((base == behind).all())

    def test_variants_fall_back_to_bell(self) -> None:
        """Both variants emit the bell when audio is unavailable."""
        player = SoundPlayer.__new__(SoundPlayer)
        player.available = False

        buf = Watched()
        with patch('sys.stdout', buf):
            player.solve_step_ahead()
            player.solve_step_behind()

        self.assertEqual(buf.getvalue(), '\a' * 2)


class TestReference(unittest.TestCase):
    """Naming the scramble of a race."""

    def setUp(self) -> None:
        """Write in a temporary folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.solves = Path(tmp.name)
        self.ghosts = self.solves / 'ghosts'
        self.ghosts.mkdir()
        self.key = scramble_to_key(SHORT_SCRAMBLE)

    def store(self, key: str, *solves: Solve) -> None:
        """Write the attempts on a scramble."""
        save_solves(3, key, list(solves), directory=self.ghosts)

    def resolve(
            self, reference: int | str, *pool: Solve,
    ) -> dict[str, Any]:
        """
        Look for a reference, the pool being the default session.

        Returns:
            What the daemon found.

        """
        save_solves(3, '', list(pool), directory=self.solves)

        return asyncio.run(DirectConsultation(self.solves).ask(
            'ghosts.get', cube_size=3, reference=reference,
        ))

    def refuse(self, reference: int | str, *pool: Solve) -> str:
        """
        Look for a reference that names nothing.

        Returns:
            Why.

        """
        with self.assertRaises(ConsultationError) as caught:
            self.resolve(reference, *pool)
        self.assertEqual(caught.exception.code, ErrorCode.NOT_FOUND)

        return str(caught.exception)

    def test_rank(self) -> None:
        """A rank is the one of a solve of the pool, from one."""
        found = self.resolve(2, make_solve(date=1, time=1), make_solve())

        self.assertEqual(found['key'], self.key)
        self.assertEqual(found['label'], '#2')
        self.assertEqual(found['solve']['date'], make_solve().date)
        self.assertTrue(found['analysable'])
        self.assertEqual(found['solves'], [])

    def test_no_such_rank(self) -> None:
        """Neither the end of the list nor past it."""
        for rank in (0, 2, 5):
            self.assertEqual(
                self.refuse(rank, make_solve()), f'Invalid solve #{ rank }',
            )

    def test_nothing_to_race(self) -> None:
        """A solve without a reconstruction is said so."""
        found = self.resolve(1, make_solve(moves=None))

        self.assertFalse(found['analysable'])

    def test_key(self) -> None:
        """The beginning of a key is enough, its solve being gone or not."""
        self.store(self.key, make_solve(), make_solve(date=1766883500))

        found = self.resolve(self.key[:4], make_solve(date=1))

        self.assertEqual(found['key'], self.key)
        self.assertEqual(found['label'], self.key[:8])
        self.assertEqual(found['solve']['date'], make_solve().date)
        self.assertEqual(len(found['solves']), 2)

    def test_corrected_solve(self) -> None:
        """The copy of the session wins over the one of the race."""
        self.store(self.key, make_solve())

        found = self.resolve(
            self.key, make_solve(date=1), make_solve(flag='+2'),
        )

        self.assertEqual(found['label'], '#2')
        self.assertEqual(found['solve']['flag'], '+2')

    def test_refused_keys(self) -> None:
        """Too short, unknown, ambiguous, or a file left empty."""
        self.store(self.key)
        for suffix in ('aa', 'bb'):
            self.store(f'abcd00000000{ suffix }', make_solve())

        for reference, message in (
                (self.key[:3], 'A scramble key needs at least 4 characters'),
                ('ffffffff', 'Invalid scramble key ffffffff'),
                (
                    'abcd',
                    'Ambiguous scramble key abcd: '  # ruff: ignore[implicit-string-concatenation-in-collection-literal]
                    'abcd00000000aa, abcd00000000bb',
                ),
                (self.key, f'Empty scramble key { self.key }'),
        ):
            with self.subTest(reference):
                self.assertEqual(self.refuse(reference), message)


class TestGhostLibrary(unittest.TestCase):  # ruff: ignore[too-many-public-methods]
    """Tests for the ghost summary and review handlers."""

    def setUp(self) -> None:
        """Point the ghost directory at a temporary folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.solves = Path(tmp.name)
        self.directory = self.solves / 'ghosts'
        self.directory.mkdir()

    @staticmethod
    def parse(*args: str) -> Namespace:
        """
        Parse a ghost command line into options.

        The tendency graph of the review follows the time graph toggle,
        whose default is read from the local display config: it is
        pinned here so the review tests never depend on it.

        Returns:
            The parsed namespace.

        """
        options = get_parser().parse_args(['ghost', *args])
        options.show_time_graph = True
        return options

    def run_command(
            self, *args: str, pool: list[Solve] | None = None,
    ) -> tuple[int, str]:
        """
        Run a ghost command.

        Args:
            args: The command line.
            pool: The solves of the default session, by default the one
                the attempts are made on the scramble of.

        Returns:
            The exit code and the rendered output.

        """
        save_solves(
            3, '', [make_solve()] if pool is None else pool,
            directory=self.solves,
        )
        recorder = RichConsole(
            record=True, width=120, theme=Theme(console_theme),
        )
        with (
                patch.object(review_mod, 'console', recorder),
                patch.object(review_mod, 'SCREEN', Screen(recorder)),
                patch.object(ghost_mod, 'console', recorder),
                patch.object(stats_mod, 'console', recorder),
                patch.object(stats_mod, 'SCREEN', Screen(recorder)),
                patch.object(
                    ghost_mod, 'Consultation',
                    DirectConsultation(self.solves),
                ),
        ):
            code = asyncio.run(ghost_mod.ghost(self.parse(*args)))

        return code, recorder.export_text()

    def summarize(self, pool: list[Solve]) -> tuple[int, str]:
        """
        Run the summary against a controlled solve pool.

        Returns:
            The exit code and the rendered output.

        """
        return self.run_command('-l', pool=pool)

    def test_summary_empty(self) -> None:
        """An empty library reports nothing recorded."""
        code, _output = self.summarize([])
        self.assertEqual(code, 1)

    def test_summary_lists_scrambles(self) -> None:
        """The summary lists a row per recorded scramble."""
        key = scramble_to_key(SHORT_SCRAMBLE)
        save_solves(3, key, [make_solve()], directory=self.directory)

        code, output = self.summarize([])

        self.assertEqual(code, 0)
        self.assertIn(SHORT_SCRAMBLE, output)

    def test_summary_names_the_reference_id(self) -> None:
        """A ghost is labelled by the id of the solve that seeded it."""
        key = scramble_to_key(SHORT_SCRAMBLE)
        save_solves(3, key, [make_solve()], directory=self.directory)

        _code, output = self.summarize(
            [make_solve(date=1), make_solve(), make_solve(date=1766883500)],
        )

        self.assertIn('#2', output)

    def test_summary_scramble_has_no_control_character(self) -> None:
        """A stored scramble cannot send a sequence to the terminal."""
        hostile = 'R U \x1b]52;c;SGk='
        save_solves(
            3, scramble_to_key(SHORT_SCRAMBLE),
            [make_solve(scramble=hostile, moves=None)],
            directory=self.directory,
        )

        _code, output = self.summarize([])

        self.assertNotIn('\x1b', output)
        self.assertIn(']52;c;', output)

    def test_summary_shows_the_scramble_key(self) -> None:
        """Each row carries the permanent key of its scramble."""
        key = scramble_to_key(SHORT_SCRAMBLE)
        save_solves(3, key, [make_solve()], directory=self.directory)

        _code, output = self.summarize([])

        self.assertIn(key[:8], output)

    def test_summary_without_matching_reference(self) -> None:
        """A ghost whose seed is out of the pool shows no id."""
        key = scramble_to_key(SHORT_SCRAMBLE)
        save_solves(3, key, [make_solve()], directory=self.directory)

        _code, output = self.summarize([make_solve(date=1)])

        self.assertIn('---', output)
        self.assertNotIn('#', output)

    def test_summary_best_counts_keyboard_attempts(self) -> None:
        """An attempt without reconstruction can hold the best time."""
        key = scramble_to_key(SHORT_SCRAMBLE)
        save_solves(
            3, key,
            [
                make_solve(date=1),
                make_solve(date=2, time=1_000_000_000, moves=None),
            ],
            directory=self.directory,
        )

        _code, output = self.summarize([])

        self.assertIn('00:01.000', output)
        self.assertNotIn('00:02.608', output)

    def test_summary_best_uses_the_official_time(self) -> None:
        """A +2 is ranked with the two seconds it costs."""
        key = scramble_to_key(SHORT_SCRAMBLE)
        save_solves(
            3, key,
            [
                make_solve(date=1),
                make_solve(date=2, time=1_000_000_000, flag='+2'),
            ],
            directory=self.directory,
        )

        _code, output = self.summarize([])

        self.assertIn('00:02.608', output)
        self.assertNotIn('00:01.000', output)

    def test_summary_of_a_scramble_never_solved(self) -> None:
        """A scramble whose attempts are all DNF has no best time."""
        key = scramble_to_key(SHORT_SCRAMBLE)
        save_solves(
            3, key,
            [make_solve(flag='DNF')],
            directory=self.directory,
        )

        code, output = self.summarize([])

        self.assertEqual(code, 0)
        self.assertIn('DNF', output)

    def test_summary_orders_by_best_time(self) -> None:
        """The fastest scramble opens the library, the DNF one closes it."""
        other = "R U R' U'"
        never = "F R F' R'"
        for scramble, solve in (
                (SHORT_SCRAMBLE, make_solve()),
                (other, make_solve(
                    scramble=other, time=1_000_000_000, moves=None,
                )),
                (never, make_solve(
                    scramble=never, moves=None, flag='DNF',
                )),
        ):
            save_solves(
                3, scramble_to_key(scramble), [solve],
                directory=self.directory,
            )

        _code, output = self.summarize([])

        self.assertLess(
            output.index('00:01.000'), output.index('00:02.608'),
        )
        self.assertLess(output.index('00:02.608'), output.index('DNF'))

    def test_review_without_attempts(self) -> None:
        """Reviewing a scramble with no stored attempts warns."""
        code, output = self.run_command('1', '-r')

        self.assertEqual(code, 1)
        self.assertIn('No ghost attempts recorded yet', output)

    def test_missing_reference(self) -> None:
        """Naming no scramble is an error, whatever is asked."""
        for args in ((), ('-r',), ('-n', '1')):
            with self.subTest(args=args):
                code, output = self.run_command(*args)

                self.assertEqual(code, 1)
                self.assertIn('Provide the id or the key', output)

    def test_unknown_reference(self) -> None:
        """Only what is said of the reference is shown."""
        for reference in ('0', '2', 'ffffffff'):
            with self.subTest(reference):
                code, output = self.run_command(reference, '-r')

                self.assertEqual(code, 1)
                self.assertTrue(output.startswith('Invalid '))

    def test_requests(self) -> None:
        """A number is a rank, a zero before it one too, the rest a key."""
        for reference, sent in (
                ('12', 12), ('007', 7), ('79ea', '79ea'), ('-', '-'),
        ):
            with self.subTest(reference):
                options = Namespace(
                    reference=reference, include_sessions=['a'],
                    exclude_sessions=['b'], devices=['c'],
                )
                self.assertEqual(ghost_mod.ghost_target(options), {
                    'reference': sent, 'sessions': ['a'],
                    'excluded': ['b'], 'devices': ['c'],
                })

    def store_attempts(self) -> None:
        """Store two attempts on the scramble of the reference solve."""
        save_solves(
            3,
            scramble_to_key(SHORT_SCRAMBLE),
            [make_solve(), make_solve(date=1766883500, time=1_000_000_000)],
            directory=self.directory,
        )

    def test_review_lists_the_attempts(self) -> None:
        """The review lists the attempts backing its statistics."""
        self.store_attempts()

        code, output = self.run_command('1', '-r')

        self.assertEqual(code, 0)
        self.assertIn('Attempts', output)
        self.assertIn('#2', output)

    def test_detail_shows_a_single_attempt(self) -> None:
        """--detail prints the detail alone, without the review."""
        self.store_attempts()

        code, output = self.run_command('1', '-n', '2')

        self.assertEqual(code, 0)
        self.assertIn('# detail, 3x3x3, #2', output)
        self.assertNotIn('Attempts', output)
        self.assertNotIn('Summary on Ghost', output)

    def test_detail_of_an_unknown_attempt(self) -> None:
        """An id naming no attempt is reported."""
        self.store_attempts()

        code, output = self.run_command('1', '-n', '9')

        self.assertEqual(code, 1)
        self.assertIn('Invalid solve #9', output)

    def test_detail_without_attempts(self) -> None:
        """Detailing a scramble never raced warns."""
        code, _output = self.run_command('1', '-n', '1')

        self.assertEqual(code, 1)


class TestGhostDisplay(unittest.TestCase):
    """Tests for the ghost segments grafted onto stopwatch lines."""

    def setUp(self) -> None:
        """Patch sound playback for each test."""
        sound_patcher = patch(
            'term_timer.interface.sounds.SoundPlayer.post',
        )
        sound_patcher.start()
        self.addCleanup(sound_patcher.stop)

    @staticmethod
    def build() -> GhostStopWatch:
        """
        Build a stopwatch harness with a recording console.

        Returns:
            The configured harness.

        """
        watch = GhostStopWatch()
        watch.console = RichConsole(record=True, width=120)
        watch.step_width = 0
        return watch

    def test_step_renders_ghost_segment(self) -> None:
        """A completed ghost step prints the split and delta segment."""
        watch = self.build()
        with patch('sys.stdout', io.StringIO()):
            watch.print_step(
                'timer_base', 6_410_000_000, 'Cross',
                htm=6, ghost_split=6_020_000_000,
            )
        output = watch.console.export_text()
        self.assertIn('👻', output)
        self.assertIn('6.02', output)
        self.assertIn('▼  +0.39', output)

    def test_first_step_holds_the_delta_column(self) -> None:
        """A step without delta keeps the ghost segment aligned."""
        watch = self.build()
        watch.step_width = 6
        with patch('sys.stdout', io.StringIO()):
            watch.print_step(
                'timer_base', 6_410_000_000, 'Cross',
                htm=6, ghost_split=6_020_000_000,
            )
            watch.print_step(
                'timer_base', 9_410_000_000, 'F2L',
                delta_time=3_000_000_000, htm=6,
                ghost_split=8_020_000_000,
            )
        first, second = [
            line for line in watch.console.export_text().splitlines()
            if '👻' in line
        ]
        self.assertEqual(first.index('👻'), second.index('👻'))

    def test_final_step_renders_verdict(self) -> None:
        """The solved checkpoint appends WIN or LOSS to the delta."""
        watch = self.build()
        with patch('sys.stdout', io.StringIO()):
            watch.print_step(
                'timer_base', 5_000_000_000, 'PLL',
                last=True, ghost_split=6_020_000_000,
            )
        output = watch.console.export_text()
        self.assertIn('6.02', output)
        self.assertIn('▲  -1.02', output)
        self.assertIn('WIN', output)

    def test_final_step_renders_loss(self) -> None:
        """Finishing behind the ghost prints LOSS."""
        watch = self.build()
        with patch('sys.stdout', io.StringIO()):
            watch.print_step(
                'timer_base', 7_000_000_000, 'PLL',
                last=True, ghost_split=6_020_000_000,
            )
        self.assertIn('LOSS', watch.console.export_text())

    def test_step_uses_the_overridden_emoji(self) -> None:
        """The ghost marker follows the stopwatch emoji."""
        watch = self.build()
        watch.ghost_emoji = '📅'
        with patch('sys.stdout', io.StringIO()):
            watch.print_step(
                'timer_base', 6_410_000_000, 'Cross',
                htm=6, ghost_split=6_020_000_000,
            )
        output = watch.console.export_text()
        self.assertIn('📅', output)
        self.assertNotIn('👻', output)

    def test_no_ghost_segment_when_inactive(self) -> None:
        """Without a ghost the step line carries no ghost marker."""
        watch = self.build()
        with patch('sys.stdout', io.StringIO()):
            watch.print_step('timer_base', 6_410_000_000, 'Cross', htm=6)
        self.assertNotIn('👻', watch.console.export_text())

    def test_running_line_carries_no_ghost_segment(self) -> None:
        """The running timer stays free of ghost markup."""
        watch = self.build()
        with patch('sys.stdout', io.StringIO()):
            watch.print_timer(6_410_000_000, 'timer_base')
        output = watch.console.export_text()
        self.assertIn('06.41', output)
        self.assertNotIn('👻', output)
