"""
Tests for the checks of the arena: a cheater for each, and honest players.

The battles are played in simulated time, with the real thresholds.
"""
import json
import unittest
from itertools import pairwise
from typing import Any
from typing import Final
from unittest.mock import patch

from cubing_algs.parsing import parse_moves
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.solver import facelets_to_facelets_algorithm
from cubing_algs.transform.invert import invert_moves
from cubing_algs.vcube import VCube

from term_timer.bluetooth.replay import parse_timed_moves
from term_timer.engine.checks import CLOCK_TOLERANCE
from term_timer.engine.checks import LATE_THRESHOLD
from term_timer.engine.checks import MatchMove
from term_timer.engine.checks import find_doubts
from term_timer.engine.checks import has_cross
from term_timer.engine.checks import is_solver_like
from term_timer.engine.checks import measure_drift
from term_timer.engine.events import Event
from term_timer.engine.events import NotAllowedError
from term_timer.engine.events import NotFoundError
from term_timer.engine.events import NotHostError
from term_timer.engine.events import Reason
from term_timer.engine.match import MatchEngine
from term_timer.engine.match import Ruling
from term_timer.engine.room import Rules
from term_timer.tests.arena import MS
from term_timer.tests.arena import Table
from term_timer.tests.arena import seconds
from term_timer.tests.terminal import ROOT

# A solve of a real cube, with its scramble
REPLAY: Final = json.loads(
    (ROOT / 'benchmarks' / 'replay.json').read_text('utf-8'),
)['solves'][0]

SCRAMBLE: Final[str] = REPLAY['scramble']

HONEST: Final = [
    (move, seconds(0.5) + milliseconds * MS)
    for move, milliseconds in parse_timed_moves(REPLAY['solution'])
    if move[0] not in 'xyz'
]


def solver_solution() -> list[str]:
    """
    Ask a solver, as a cheater would.

    Returns:
        The moves.

    """
    cube = VCube()
    cube.rotate(parse_moves(SCRAMBLE))

    return [str(move) for move in facelets_to_facelets_algorithm(
        cube.state, SOLVED_FACELETS_3x3x3,
    )]


def solve(table: Table, player: str) -> None:
    """Solve the cube of a player as it was recorded, from now on."""
    former = 0
    for move, date in HONEST:
        table.turn(player, move, step=date - former)
        former = date


class CheckTestCase(unittest.TestCase):
    """Ann solves in her own way, against Bob."""

    def setUp(self) -> None:
        """Play on the scramble of the recorded solve."""
        scrambles = patch('term_timer.tests.arena.SCRAMBLES', (SCRAMBLE,))
        scrambles.start()
        self.addCleanup(scrambles.stop)

    @staticmethod
    def begin(
            *, matches: int = 5, bots: tuple[str, ...] = (),
    ) -> Table:
        """
        Go up to the GO.

        Returns:
            The table.

        """
        table = Table(Rules(matches=matches))
        table.battle(
            *(name for name in ('bob', 'ann') if name not in bots), bots=bots,
        )
        table.start('bob', 'ann')

        return table

    @staticmethod
    def play(  # ruff: ignore[too-many-parameters]
            table: Table, moves: list[tuple[str, int]], *,
            heard: list[int] | None = None,
            cube: list[int | None] | None = None,
            serials: list[int] | None = None,
            history: tuple[int, ...] = (),
    ) -> dict[str, Any]:
        """
        Solve the cube of Ann.

        Args:
            table: The table, on its GO.
            moves: The moves, and what Ann says of their date, since the GO.
            heard: When the arena hears them, since the GO: at once by
                default.
            cube: What the cube says of their date, in milliseconds.
            serials: What it counts.
            history: The ranks of those told after the fact.

        Returns:
            The result of Ann.

        """
        go = table.now
        for rank, (move, date) in enumerate(moves):
            arrival = go + (date if heard is None else heard[rank])
            table.wait(max(arrival - table.now, 0) / seconds(1))

            stamp = cube[rank] if cube else 7000 + date // MS

            def turned(
                    engine: MatchEngine, move: str = move, rank: int = rank,
                    clock: int = go + table.offsets['ann'] + date,
                    stamp: int | None = stamp,
            ) -> list[Event]:
                return engine.move(
                    move, clock, arrival=table.now, history=rank in history,
                    serial=(serials[rank] if serials else rank) % 256,
                    cube_timestamp=stamp,
                )

            table.hear(table.room.act('ann', turned, table.now))

        return table.data('match.result', 'ann')[-1]

    def verdict(
            self, moves: list[tuple[str, int]], **said: Any,  # ruff: ignore[any-type]
    ) -> tuple[str, list[str]]:
        """
        Solve the cube of Ann, and see what is thought of it.

        Returns:
            The verdict, and its reasons.

        """
        result = self.play(self.begin(), moves, **said)
        self.assertEqual(result['cause'], 'solved')

        return result['verdict'], result['reasons']


class TestHonest(CheckTestCase):
    """What a real cube and a real network do is no cheat."""

    def test_recorded(self) -> None:
        """A recorded solve is verified, and its time is the one told."""
        table = self.begin()
        result = self.play(table, HONEST)
        self.assertEqual(
            (result['verdict'], result['reasons'], result['time']),
            ('verified', [], HONEST[-1][1]),
        )

    def test_silent_cube(self) -> None:
        """A cube without a clock is not suspected for it."""
        self.assertEqual(
            self.verdict(HONEST, cube=[None] * len(HONEST)), ('verified', []),
        )

    def test_worst_clock(self) -> None:
        """The worst clock ever measured passes, with the radio on it."""
        self.assertEqual(self.verdict(HONEST, cube=[
            round(date / MS * 1.017) + rank % 3 * 60
            for rank, (_, date) in enumerate(HONEST)
        ]), ('verified', []))

    def test_long_solve(self) -> None:
        """That clock passes as well when the radio no longer counts."""
        self.assertLess(measure_drift([
            MatchMove('R', seconds(5 * rank), round(5000 * rank * 1.017))
            for rank in range(100)
        ]), CLOCK_TOLERANCE)

    def test_network_gone(self) -> None:
        """Four seconds of silence in the middle cost nothing."""
        middle = HONEST[len(HONEST) // 2][1]
        self.assertEqual(self.verdict(HONEST, heard=[
            max(date, middle + seconds(4))
            if middle <= date < middle + seconds(4) else date
            for _, date in HONEST
        ]), ('verified', []))

    def test_recovered_move(self) -> None:
        """A move told late is dated then, and holds back those after it."""
        rank = len(HONEST) // 2
        told = HONEST[rank][1] + seconds(1.6)
        moves = [*HONEST]
        moves[rank] = (moves[rank][0], told)
        cube: list[int | None] = [date // MS for _, date in HONEST]
        cube[rank] = None
        self.assertEqual(self.verdict(
            moves, cube=cube, history=(rank,), heard=[
                date if index < rank else max(date, told)
                for index, (_, date) in enumerate(HONEST)
            ],
        ), ('verified', []))

    def test_bot(self) -> None:
        """A bot has no hand, and is announced as such."""
        table = self.begin(bots=('ann',))
        result = self.play(table, [
            (move, (rank + 1) * 40 * MS)
            for rank, move in enumerate(solver_solution())
        ])
        self.assertEqual(result['verdict'], 'verified')

    def test_given_up(self) -> None:
        """Nobody is suspected of having done little."""
        table = self.begin()
        go = table.now
        for move in solver_solution()[:-1]:
            table.wait(0.02)
            table.turn('ann', move)
        table.hear(table.room.act(
            'ann', lambda engine: engine.stop('ann', go), table.now,
        ))
        result, = table.data('match.result', 'ann')
        self.assertEqual(
            (result['cause'], result['verdict']), ('stopped', 'verified'),
        )

    def test_cross(self) -> None:
        """A cross is seen on any side."""
        for move in 'URFDLB':
            with self.subTest(move):
                cube = VCube()
                cube.rotate(move)
                self.assertTrue(has_cross(cube.state))
        cube = VCube()
        cube.rotate(parse_moves(SCRAMBLE))
        self.assertFalse(has_cross(cube.state))

    def test_nothing_turned(self) -> None:
        """Without a move, or with rotations only, there is no doubt."""
        for trace in ([], [MatchMove('y', 1)]):
            with self.subTest(trace=trace):
                self.assertEqual(
                    find_doubts(
                        trace, 0, 0, SOLVED_FACELETS_3x3x3, by_hand=True,
                    ),
                    (),
                )

    def test_through_a_cross(self) -> None:
        """A short solution with a cross, soon or late, is a human one."""
        moves = parse_moves("R U R' U' " * 5)
        for lead in ('', "F' D "):
            solution = parse_moves(lead) + moves
            cube = VCube()
            cube.rotate(solution.transform(invert_moves))
            with self.subTest(lead=lead):
                self.assertEqual(has_cross(cube.state), not lead)
                self.assertFalse(is_solver_like(solution, cube.state))


class TestCheaters(CheckTestCase):
    """Each way to cheat has its reason."""

    def test_missing_move(self) -> None:
        """A move hidden is seen in the counter of the cube."""
        self.assertEqual(
            self.verdict(HONEST, serials=[
                rank + (rank > 20) for rank in range(len(HONEST))
            ]),
            ('refused', ['serial_gap']),
        )

    def test_clock_backwards(self) -> None:
        """A clock set back in the middle of a solve is seen."""
        back = HONEST[30][1] - HONEST[31][1] - 1
        moves = [
            (move, date + (back if rank > 30 else 0))
            for rank, (move, date) in enumerate(HONEST)
        ]
        self.assertEqual(
            self.verdict(moves), ('refused', ['clock_backwards']),
        )

    def test_late_batch(self) -> None:
        """A solve made at leisure, and sent whole, did not take its time."""
        end = HONEST[-1][1]
        self.assertGreater(end - HONEST[0][1], LATE_THRESHOLD)
        self.assertEqual(
            self.verdict(HONEST, heard=[end] * len(HONEST)),
            ('refused', ['late_batch']),
        )

    def test_cube_drift(self) -> None:
        """Dates that go slower than the cube are not the ones of a clock."""
        moves = [(move, round(date * 0.9)) for move, date in HONEST]
        # The arrivals are made up as well, or they would tell more
        self.assertEqual(
            self.verdict(moves, cube=[date // MS for _, date in HONEST]),
            ('suspect', ['clock_drift']),
        )

    def test_arrival_drift(self) -> None:
        """A client telling less than the arena counts is seen."""
        for won, expected in (
                (seconds(1) - MS, ('verified', [])),
                (seconds(1) + MS, ('suspect', ['arrival_drift'])),
        ):
            with self.subTest(won=won):
                self.assertEqual(self.verdict(HONEST, heard=[
                    round(date * (1 + won / HONEST[-1][1]))
                    for _, date in HONEST
                ]), expected)

    def test_head_start(self) -> None:
        """Moves made before the GO and heard after it are no gift."""
        for ahead, expected in (
                (seconds(0.5) - MS, ('verified', [])),
                (seconds(0.5) + MS, ('suspect', ['arrival_drift'])),
        ):
            with self.subTest(ahead=ahead):
                early = ahead + HONEST[0][1]
                self.assertEqual(self.verdict(
                    [(HONEST[0][0], HONEST[0][1] - early), *HONEST[1:]],
                    heard=[MS, *(date for _, date in HONEST[1:])],
                ), expected)

    def test_regular_cadence(self) -> None:
        """A hand hesitates."""
        self.assertEqual(
            self.verdict([
                (move, (rank + 1) * 300 * MS + rank % 3 * 50 * MS)
                for rank, (move, _) in enumerate(HONEST)
            ]),
            ('suspect', ['regular_cadence']),
        )

    def test_speed(self) -> None:
        """A hand has its limits."""
        pace = [
            (after - before) // 20
            for (_, before), (_, after) in pairwise(HONEST)
        ]
        dates = [seconds(0.5) + sum(pace[:rank]) for rank in range(len(HONEST))]
        self.assertEqual(
            self.verdict([
                (move, date)
                for (move, _), date in zip(HONEST, dates, strict=True)
            ]),
            ('suspect', ['tps_out_of_range']),
        )

    def test_solver(self) -> None:
        """A solution no human finds is seen, turned as a human would."""
        solution = solver_solution()
        self.assertEqual(
            self.verdict([
                (move, HONEST[rank * 3][1])
                for rank, move in enumerate(solution)
            ]),
            ('suspect', ['solver_like']),
        )

    def test_former_solve(self) -> None:
        """Another scramble makes the moves of a former solve useless."""
        table = Table()
        with patch('term_timer.tests.arena.SCRAMBLES', ("R U F' L2 D B",)):
            table.battle('bob', 'ann')
            table.start('bob', 'ann')
        for move, _ in HONEST:
            table.turn('ann', move)
        self.assertEqual(table.data('match.result', 'ann'), [])


class TestRulings(CheckTestCase):
    """The host decides, and the rankings follow."""

    def suspected(self, matches: int = 1) -> Table:
        """
        End a match Ann wins too well.

        Returns:
            The table.

        """
        table = self.begin(matches=matches)
        self.play(table, [
            (move, (rank + 1) * 100 * MS)
            for rank, move in enumerate(solver_solution())
        ])
        solve(table, 'bob')

        return table

    @staticmethod
    def judge(
            table: Table, ruling: Ruling, *, host: str = 'bob',
            match: str = 'm1', player: str = 'ann',
    ) -> None:
        """Decide of a result."""
        table.hear(table.room.judge(host, match, player, ruling, table.now))

    def test_refused_by_the_host(self) -> None:
        """A suspect is ranked, until the host refuses it."""
        table = self.suspected()
        self.assertEqual(
            table.room.snapshot['match.end']['ranking'], ['ann', 'bob'],
        )
        told = table.data('match.end')[0]

        self.judge(table, Ruling.REFUSE)
        ruling, = table.data('match.ruling')
        self.assertEqual(
            {name: ruling[name] for name in ('match', 'player', 'ruling')},
            {'match': 'm1', 'player': 'ann', 'ruling': 'refuse'},
        )
        self.assertEqual(ruling['ranking'], ['bob'])
        self.assertEqual(
            [(line['player'], line['times'][0] > 0)
             for line in ruling['standings']],
            [('bob', True), ('ann', False)],
        )

        # Whoever comes later sees the same, what was told being told
        for topic in ('match.end', 'room.result'):
            self.assertEqual(
                table.room.snapshot[topic]['standings'], ruling['standings'],
            )
        self.assertEqual(table.room.snapshot['match.end']['ranking'], ['bob'])
        self.assertEqual(told['ranking'], ['ann', 'bob'])
        results = {line['player']: line for line in table.room.results}
        self.assertEqual(
            (results['ann']['ruling'], results['ann']['verdict']),
            ('refuse', 'suspect'),
        )
        self.assertIsNone(results['bob']['ruling'])

        # A host may change their mind
        self.judge(table, Ruling.ACCEPT)
        self.assertEqual(
            table.data('match.ruling')[-1]['ranking'], ['ann', 'bob'],
        )

    def test_lost_move(self) -> None:
        """A solve stopped by hand is worth its time, once accepted."""
        table = self.begin(matches=1)
        for move, _ in HONEST[:-1]:
            table.turn('ann', move, step=MS)
        table.hear(table.room.act(
            'ann', lambda engine: engine.stop('ann', 0), table.now,
        ))
        result, = table.data('match.result', 'ann')
        self.assertEqual((result['cause'], result['flag']), ('stopped', 'DNF'))
        self.judge(table, Ruling.ACCEPT)
        self.assertEqual(table.data('match.ruling')[0]['ranking'], ['ann'])

        solve(table, 'bob')
        end = table.room.snapshot['match.end']
        self.assertEqual(end['ranking'], ['ann', 'bob'])
        self.assertEqual(end['standings'][0]['times'], [result['time']])

    def test_refused_by_the_checks(self) -> None:
        """What is impossible is not ranked, unless the host says so."""
        table = self.begin(matches=1)
        self.play(table, HONEST, serials=[
            rank + (rank > 20) for rank in range(len(HONEST))
        ])
        self.judge(table, Ruling.ACCEPT)
        self.assertEqual(table.data('match.ruling')[0]['ranking'], ['ann'])

    def test_former_matches(self) -> None:
        """A match may be judged during the next one, and the next battle."""
        table = self.suspected(matches=2)
        table.wait(11)
        self.assertEqual(table.phase, 'scrambling')
        self.judge(table, Ruling.REFUSE)
        ruling = table.data('match.ruling')[-1]
        self.assertEqual(ruling['ranking'], ['bob'])
        self.assertNotIn('match.end', table.room.snapshot)

        table.start('bob', 'ann')
        for player in ('bob', 'ann'):
            solve(table, player)
        standings = table.room.snapshot['room.result']['standings']
        self.assertEqual(
            {line['player']: line['times'][0] > 0 for line in standings},
            {'bob': True, 'ann': False},
        )

        table.ready('bob', 'ann')
        table.start('bob', 'ann')
        for player in ('bob', 'ann'):
            solve(table, player)
        end = table.room.snapshot['match.end']
        self.judge(table, Ruling.ACCEPT)
        ruling = table.data('match.ruling')[-1]
        self.assertEqual(ruling['ranking'], ['ann', 'bob'])
        self.assertEqual(len(ruling['standings'][0]['times']), 2)
        self.assertEqual(table.room.snapshot['match.end'], end)

    def test_not_allowed(self) -> None:
        """Only the host rules, on what is doubtful."""
        table = self.suspected()
        for error, asked in (
                (NotHostError, {'host': 'ann'}),
                (NotFoundError, {'match': 'm2'}),
                (NotFoundError, {'player': 'eve'}),
                (NotAllowedError, {'player': 'bob'}),
        ):
            with self.subTest(asked), self.assertRaises(error):
                self.judge(table, Ruling.REFUSE, **asked)
        self.assertEqual(table.data('match.ruling'), [])

    def test_reasons_published(self) -> None:
        """The arrivals, seen by the arena alone, are kept there."""
        table = self.suspected()
        solve = table.data('match.end')[0]['solves'][0]
        self.assertNotIn('arrival', solve['moves'][0])
        result = table.data('match.result', 'ann')[0]
        self.assertEqual(
            result['reasons'], [Reason.REGULAR_CADENCE, Reason.SOLVER_LIKE],
        )
