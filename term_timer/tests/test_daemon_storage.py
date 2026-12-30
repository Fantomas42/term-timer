"""Tests for the session files of the daemon."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from term_timer import stats
from term_timer.daemon.report import broken_records
from term_timer.daemon.report import solve_steps
from term_timer.daemon.report import stats_report
from term_timer.daemon.storage import SolveStore
from term_timer.daemon.storage import StorageError
from term_timer.in_out import load_solves
from term_timer.protocol.frames import ProtocolError
from term_timer.solve import Solve
from term_timer.solve import SolveData
from term_timer.tests.writing import save_solves

SECOND = 1_000_000_000


def solve_data(date: int, seconds: float = 20) -> SolveData:
    """
    Make a solve up.

    Returns:
        The solve, as it is stored.

    """
    return {
        'date': date, 'time': int(seconds * SECOND),
        'scramble': 'R U', 'timer': 'Term-Timer', 'moves': "U'@0 R'@900",
    }


class TestSolveStore(unittest.TestCase):
    """The file is shared, and nothing of the others is lost."""

    def setUp(self) -> None:
        """Prepare a session of two solves."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.store = SolveStore(3, '', directory=self.directory)
        self.store.add(solve_data(1))
        self.store.add(solve_data(2))

    def dates(self) -> list[int]:
        """
        Read the file.

        Returns:
            The dates of its solves.

        """
        return [
            solve.date for solve in load_solves(3, '', self.directory)
        ]

    def test_same_file_as_version_1(self) -> None:
        """Both versions write the same characters."""
        written = self.store.path.read_text('utf-8')
        save_solves(
            3, '', [Solve(**solve_data(1)), Solve(**solve_data(2))],
            self.directory,
        )

        self.assertEqual(self.store.path.name, '3x3x3.json')
        self.assertEqual(self.store.path.read_text('utf-8'), written)

    def test_delete(self) -> None:
        """A solve is deleted by its number and its date."""
        self.store.add(solve_data(3))

        self.assertEqual(self.store.delete(2, 2), 2)

        self.assertEqual(self.dates(), [1, 3])

    def test_edit(self) -> None:
        """Only what is said changes, each solve keeping the others."""
        data = solve_data(3)
        del data['moves']
        self.store.add(data)
        before = json.loads(self.store.path.read_text('utf-8'))

        self.store.edit(3, 3, flag='DNF')
        self.store.edit(3, 3, comment='late')
        self.assertEqual(
            json.loads(self.store.path.read_text('utf-8')),
            [*before[:2], {**before[2], 'flag': 'DNF', 'comment': 'late'}],
        )

        # An empty one is none, and leaves no field behind
        self.store.edit(3, 3, flag='', comment='')
        self.assertEqual(
            json.loads(self.store.path.read_text('utf-8')), before,
        )

    def test_not_the_one_designated(self) -> None:
        """A number that means another solve writes nothing."""
        before = self.store.path.read_text('utf-8')
        for number, date, code in (
                (1, 2, 'conflict'), (2, 1, 'conflict'),
                (0, 2, 'not_found'), (-1, 1, 'not_found'),
                (3, 3, 'not_found'),
        ):
            with self.subTest(number=number, date=date):
                with self.assertRaises(ProtocolError) as caught:
                    self.store.delete(number, date)
                self.assertEqual(caught.exception.code, code)
                with self.assertRaises(ProtocolError) as caught:
                    self.store.edit(number, date, comment='x')
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(self.store.path.read_text('utf-8'), before)

    def test_same_date_twice(self) -> None:
        """Two solves of one second: only the one designated goes."""
        self.store.add(solve_data(2, 30))
        self.store.delete(3, 2)

        self.assertEqual(
            [solve['time'] for solve in self.store.known],
            [20 * SECOND, 20 * SECOND],
        )

    def test_flag_of_a_cube(self) -> None:
        """The moves decide of the flag, and the comment goes with it."""
        before = self.store.path.read_text('utf-8')
        with self.assertRaises(ProtocolError) as caught:
            self.store.edit(1, 1, flag='DNF', comment='x')

        self.assertEqual(caught.exception.code, 'not_allowed')
        self.assertEqual(self.store.path.read_text('utf-8'), before)

    def test_unreadable_never_written(self) -> None:
        """A damaged file is left as it is, for its owner to repair."""
        for content in ('[{', '{"date": 1}', 'null', '[{"date": 1}]', '\xff'):
            with self.subTest(content=content):
                self.store.path.write_bytes(content.encode('latin-1'))
                for write in (
                        lambda: self.store.delete(1, 1),
                        lambda: self.store.edit(1, 1, comment='x'),
                        lambda: self.store.add(solve_data(3)),
                ):
                    with self.assertRaises(StorageError):
                        write()
                self.assertEqual(
                    self.store.path.read_bytes(), content.encode('latin-1'),
                )

    def test_names(self) -> None:
        """A session has the file version 1 gives it."""
        for name, file in (
                ('default', '4x4x4.json'), ('soir été', '4x4x4-soir été.json'),
        ):
            store = SolveStore(4, name, directory=self.directory)
            store.add(solve_data(1))

            self.assertEqual(store.path.name, file)
            self.assertEqual(len(load_solves(4, name, self.directory)), 1)

    def test_written_by_someone_else(self) -> None:
        """What another program writes meanwhile stays."""
        other = SolveStore(3, '', directory=self.directory)
        other.add(solve_data(3))
        self.store.add(solve_data(4))
        other.withdraw(solve_data(1))
        self.store.correct(solve_data(3), 'DNF')
        self.store.withdraw(solve_data(4))

        self.assertEqual(self.dates(), [2, 3])
        self.assertEqual(self.store.solves()[1].flag, 'DNF')

    def test_correct_keeps_the_rest(self) -> None:
        """A comment written before the decision survives it."""
        content = json.loads(self.store.path.read_text('utf-8'))
        content[1]['comment'] = 'Lucky'
        self.store.path.write_text(json.dumps(content), 'utf-8')
        self.store.correct(solve_data(2), '+2')

        solve = load_solves(3, '', self.directory)[1]
        self.assertEqual((solve.flag, solve.comment), ('+2', 'Lucky'))
        self.assertEqual(
            list(json.loads(self.store.path.read_text('utf-8'))[1]),
            ['date', 'time', 'scramble', 'flag', 'timer', 'moves', 'comment'],
        )

    def test_gone(self) -> None:
        """A solve deleted meanwhile is not written again."""
        with self.assertLogs('term_timer.daemon.storage', 'WARNING') as log:
            self.store.correct(solve_data(9), 'DNF')
            self.store.withdraw(solve_data(9))

        self.assertEqual(len(log.output), 2)
        self.assertEqual(self.dates(), [1, 2])

    def test_damaged_file(self) -> None:
        """A file nobody can read is never written over."""
        for content in ('[{', '{}x', '[{"date": 1}]', '[3]', '3',
                        '[{"date": 1, "time": 1, "scramble": "", "x": 1}]'):
            self.store.path.write_text(content, 'utf-8')

            with self.subTest(content=content):
                with self.assertRaises(StorageError):
                    self.store.add(solve_data(3))
                self.assertEqual(
                    self.store.path.read_text('utf-8'), content,
                )
                self.assertEqual(len(self.store.known), 2)

    def test_full_disk(self) -> None:
        """A write that fails leaves the file as it was."""
        with (
                patch(
                    'term_timer.daemon.storage.write_atomically',
                    side_effect=OSError('No space left'),
                ),
                self.assertRaises(StorageError),
        ):
            self.store.add(solve_data(3))

        self.assertEqual(self.dates(), [1, 2])
        self.assertEqual(len(self.store.known), 2)

    def test_free_play(self) -> None:
        """A free play only lives in memory."""
        store = SolveStore(3, '', free_play=True, directory=self.directory)
        store.load()
        store.add(solve_data(3))

        self.assertEqual(len(store.solves()), 1)
        self.assertEqual(self.dates(), [1, 2])

    def test_directory_not_made(self) -> None:
        """A directory that cannot be made is told as a full disk is."""
        (self.directory / 'taken').write_text('', 'utf-8')
        store = SolveStore(3, '', directory=self.directory / 'taken' / 'in')
        with (
                patch.object(store, 'load'),
                self.assertRaisesRegex(StorageError, 'cannot be made'),
        ):
            store.receive(solve_data(1))


class TestReport(unittest.TestCase):
    """The figures are the ones of version 1, spelled for a client."""

    @staticmethod
    def solves(*seconds: float) -> list[Solve]:
        """
        Make solves up, 0 making a DNF.

        Returns:
            The solves.

        """
        return [
            Solve(
                index, int((value or 10) * SECOND), 'R U',
                flag='' if value else 'DNF',
            )
            for index, value in enumerate(seconds)
        ]

    def test_empty(self) -> None:
        """A new session has no figure to show."""
        self.assertEqual(stats_report(3, []), {
            'count': 0, 'best': None, 'mean': None,
            'ao5': None, 'ao12': None, 'ao100': None,
            'delta': None, 'series': [], 'projections': [],
        })

    def test_stats(self) -> None:
        """An average not reached is missing, a DNF one is 0."""
        with patch.object(stats, 'STATS_TRIM', 'p5'):
            report = stats_report(3, self.solves(10, 11, 12, 13, 14))
            alone = stats_report(3, self.solves(10))
            missed = stats_report(3, self.solves(10, 0, 0, 13, 14))

        self.assertEqual(report['count'], 5)
        self.assertEqual(report['best'], 10 * SECOND)
        self.assertEqual(report['ao5'], 12 * SECOND)
        self.assertIsNone(report['ao12'])
        self.assertEqual(missed['ao5'], 0)
        self.assertEqual(report['delta'], SECOND)
        self.assertIsNone(alone['delta'])
        self.assertEqual(alone['series'], [])
        self.assertEqual(report['series'], [
            {'kind': 'mo', 'size': 3, 'value': 13 * SECOND},
            {'kind': 'ao', 'size': 5, 'value': 12 * SECOND},
        ])

    def test_projections(self) -> None:
        """The next solve knows what it is worth."""
        with (
                patch('term_timer.config.STATS_AO_PROJECTIONS', [5, 12]),
                patch.object(stats, 'STATS_TRIM', 'p5'),
        ):
            short = stats_report(3, self.solves(10, 11, 12, 13))
            full = stats_report(3, self.solves(10, 11, 12, 13, 14))
            always = stats_report(3, self.solves(10, 0, 0, 10, 10, 10))

        self.assertEqual(short['projections'], [{
            'size': 5, 'best': 11 * SECOND, 'worst': 12 * SECOND,
            'target': None,
        }])
        self.assertEqual(full['projections'][0]['target'], 11 * SECOND)
        self.assertEqual(always['projections'][0]['target'], 'any')

    def test_records(self) -> None:
        """A record is broken, never set by the first solve."""
        solves = self.solves(10, 11, 12, 13, 14, 9)
        with (
                patch(
                    'term_timer.config.STATS_SESSION_SERIES',
                    [('mo', 3), ('ao', 5), ('ao', 12)],
                ),
                patch.object(stats, 'STATS_TRIM', 'p5'),
        ):
            self.assertEqual(
                [
                    kind for kind, *_
                    in broken_records(3, solves[:-1], solves)
                ],
                ['single'],
            )
            self.assertEqual(
                broken_records(
                    3, solves[:-1], [*solves[:-1], *self.solves(2)],
                )[1:],
                [('mo3', 29 * SECOND // 3, 11 * SECOND)],
            )
        self.assertEqual(broken_records(3, [], solves[:1]), [])

    def test_analysis_that_fails(self) -> None:
        """A solve is told even when its analysis breaks."""
        solve = Solve(1, 5, "R U R' U'", moves="U@0 R@5 U'@9 R'@20")
        solve.method_name = 'cf4op'
        self.assertTrue(solve_steps(solve))
        self.assertEqual(solve_steps(Solve(1, 5, 'R U')), [])

        with (
                patch.object(
                    Solve, 'analysable', property(lambda _: 1 // 0),
                ),
                self.assertLogs('term_timer.daemon.report', 'ERROR'),
        ):
            self.assertEqual(solve_steps(solve), [])
