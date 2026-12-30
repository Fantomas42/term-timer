"""Tests for in out."""
import errno
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from term_timer.fsrs.storage import CaseTraining
from term_timer.in_out import list_training_steps
from term_timer.in_out import load_all_solves
from term_timer.in_out import load_scrambles
from term_timer.in_out import load_solves
from term_timer.in_out import read_trainings
from term_timer.in_out import write_atomically


class TestInOut(unittest.TestCase):
    """Tests for solve loading and saving functionality."""

    def test_load_solves_non_existing_file(self) -> None:
        """Test loading solves from a non-existing file returns empty list."""
        with tempfile.TemporaryDirectory() as tmp:
            solves = load_solves(3, 'default', directory=Path(tmp))

        self.assertEqual(solves, [])

    def test_load_solves_remembers_directory(self) -> None:
        """Each loaded solve knows the directory it was read from."""
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / '3x3x3-2026-09-24.json').write_text(
                json.dumps([{'date': 100, 'time': 10, 'scramble': 'R U'}]),
                encoding='utf-8',
            )
            solves = load_solves(3, '2026-09-24', directory=directory)

        self.assertEqual(len(solves), 1)
        self.assertEqual(solves[0].directory, directory)

    def test_broken_solves_name_their_file(self) -> None:
        """A solve that cannot be read tells which file it is in."""
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / '3x3x3.json').write_text('[{"nope": 1}]', 'utf-8')
            with self.assertRaises(TypeError) as caught:
                load_solves(3, '', directory=directory)

        self.assertEqual(caught.exception.__notes__, ['3x3x3.json'])

    def test_no_file_of_scrambles(self) -> None:
        """A file that is not there has no scramble."""
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_scrambles(Path(tmp) / 'none.txt'), [])


class TestLoadAllSolves(unittest.TestCase):
    """Tests for multi-session loading with device and dedup filters."""

    def setUp(self) -> None:
        """Create a temporary solves directory for fixture files."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)

    def write_session(
            self,
            session: str,
            solves: list[dict[str, object]],
    ) -> None:
        """Write a session JSON fixture into the temporary directory."""
        suffix = f'-{ session }' if session != 'default' else ''
        path = self.directory / f'3x3x3{ suffix }.json'
        path.write_text(json.dumps(solves), encoding='utf-8')

    def test_single_session_devices_filter(self) -> None:
        """A single included session is still filtered by devices."""
        self.write_session('cstimer', [
            {'date': 100, 'time': 10, 'scramble': 'R U',
             'device': 'GAN356 i3'},
            {'date': 200, 'time': 11, 'scramble': 'R U',
             'device': 'MoYu AI'},
        ])

        solves = load_all_solves(
            3, ['cstimer'], [], ['GAN356 i3'],
            directory=self.directory,
        )

        self.assertEqual(len(solves), 1)
        self.assertEqual(solves[0].device, 'GAN356 i3')

    def test_multi_session_devices_filter(self) -> None:
        """Multiple included sessions are filtered by devices."""
        self.write_session('cstimer', [
            {'date': 100, 'time': 10, 'scramble': 'R U',
             'device': 'GAN356 i3'},
        ])
        self.write_session('cubeast', [
            {'date': 200, 'time': 11, 'scramble': 'R U',
             'device': 'MoYu AI'},
            {'date': 300, 'time': 12, 'scramble': 'R U',
             'device': 'GAN356 i3'},
        ])

        solves = load_all_solves(
            3, ['cstimer', 'cubeast'], [], ['GAN356 i3'],
            directory=self.directory,
        )

        self.assertEqual(len(solves), 2)
        self.assertTrue(
            all(solve.device == 'GAN356 i3' for solve in solves),
        )

    def test_deduplication_across_sessions(self) -> None:
        """Two solves sharing the same date collapse into one."""
        self.write_session('cstimer', [
            {'date': 100, 'time': 10, 'scramble': 'R U'},
        ])
        self.write_session('cubeast', [
            {'date': 100, 'time': 10, 'scramble': 'R U'},
            {'date': 200, 'time': 11, 'scramble': 'R U'},
        ])

        solves = load_all_solves(
            3, [], [], [],
            directory=self.directory,
        )

        self.assertEqual(len(solves), 2)
        self.assertEqual([solve.date for solve in solves], [100, 200])

    def test_devices_filter_applied_before_deduplication(self) -> None:
        """On date collision the solve of the requested device survives."""
        self.write_session('cstimer', [
            {'date': 100, 'time': 10, 'scramble': 'R U',
             'device': 'MoYu AI'},
        ])
        self.write_session('cubeast', [
            {'date': 100, 'time': 12, 'scramble': 'R U',
             'device': 'GAN356 i3'},
        ])

        solves = load_all_solves(
            3, [], [], ['GAN356 i3'],
            directory=self.directory,
        )

        self.assertEqual(len(solves), 1)
        self.assertEqual(solves[0].device, 'GAN356 i3')

    def test_result_sorted_by_date(self) -> None:
        """The merged result is sorted chronologically."""
        self.write_session('cstimer', [
            {'date': 300, 'time': 10, 'scramble': 'R U'},
            {'date': 100, 'time': 11, 'scramble': 'R U'},
        ])
        self.write_session('cubeast', [
            {'date': 200, 'time': 12, 'scramble': 'R U'},
        ])

        solves = load_all_solves(
            3, [], [], [],
            directory=self.directory,
        )

        self.assertEqual(
            [solve.date for solve in solves],
            [100, 200, 300],
        )


class TestTrainingsSolution(unittest.TestCase):
    """Tests for the custom per-case solution persistence."""

    def test_as_save_includes_solution_when_set(self) -> None:
        """A non-empty solution is serialized under the solution key."""
        case = CaseTraining(
            code='Sune',
            last_date=1700000000,
            timings=[1234],
            solution="R U R' U R U2 R'",
        )

        self.assertEqual(case.as_save['solution'], "R U R' U R U2 R'")

    def test_as_save_omits_empty_solution(self) -> None:
        """An empty solution leaves the solution key out of the payload."""
        case = CaseTraining(
            code='Sune',
            last_date=1700000000,
            timings=[1234],
        )

        self.assertNotIn('solution', case.as_save)


class TestReadTrainings(unittest.TestCase):
    """read_trainings is the side-effect free, fault tolerant reader."""

    def setUp(self) -> None:
        """Point the trainings directory at a temporary folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name) / 'trainings'

        patcher = patch(
            'term_timer.in_out.TRAININGS_DIRECTORY', self.directory,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, content: str) -> None:
        """Write the raw content of the CFOP/OLL training file."""
        (self.directory / 'CFOP').mkdir(parents=True, exist_ok=True)
        (self.directory / 'CFOP' / 'OLL.json').write_text(
            content, encoding='utf-8',
        )

    def test_missing_file(self) -> None:
        """A missing file is None, and no directory gets created."""
        self.assertIsNone(read_trainings('CFOP', 'OLL'))
        self.assertFalse(self.directory.exists())

    def test_truncated_file(self) -> None:
        """A file cut in the middle of a write is None, not an error."""
        self.write('{"27": {"last_date": 17000')

        self.assertIsNone(read_trainings('CFOP', 'OLL'))

    def test_malformed_entry(self) -> None:
        """Valid JSON missing a mandatory key is None, not an error."""
        self.write(json.dumps({'27': {'timings': [1234]}}))

        self.assertIsNone(read_trainings('CFOP', 'OLL'))

    def test_valid_file(self) -> None:
        """Times and the solution chosen by hand are read."""
        self.write(json.dumps({
            '27': {
                'last_date': 1700000000,
                'timings': [1234, 2345],
                'solution': "R U R' U R U2 R'",
            },
        }))

        trainings = read_trainings('CFOP', 'OLL')
        assert trainings is not None  # ruff: ignore[assert]
        self.assertEqual(trainings.cases['27'], CaseTraining(
            code='27', last_date=1700000000, timings=[1234, 2345],
            solution="R U R' U R U2 R'",
        ))


class TestListTrainingSteps(unittest.TestCase):
    """list_training_steps finds the trained steps of a method."""

    def test_missing_directory(self) -> None:
        """No trainings directory means no step, and nothing created."""
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / 'trainings'
            with patch('term_timer.in_out.TRAININGS_DIRECTORY', directory):
                self.assertEqual(list_training_steps('CFOP'), [])
            self.assertFalse(directory.exists())

    def test_steps_sorted(self) -> None:
        """Every JSON file is a step, listed by name."""
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'CFOP').mkdir()
            for name in ('PLL.json', 'F2L.json', 'OLL.json', 'notes.txt'):
                (directory / 'CFOP' / name).write_text('{}', encoding='utf-8')

            with patch('term_timer.in_out.TRAININGS_DIRECTORY', directory):
                self.assertEqual(
                    list_training_steps('CFOP'), ['F2L', 'OLL', 'PLL'],
                )


class TestAtomicWrite(unittest.TestCase):
    """A write replaces the file whole or leaves it untouched."""

    ORIGINAL = '[{"date": 1}]'

    # A content the file cannot encode: the write fails after the file is
    # opened, as a process killed in the middle would.
    UNENCODABLE = '[\udc80]'

    def setUp(self) -> None:
        """Write a file."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.source = self.directory / '3x3x3.json'
        self.source.write_text(self.ORIGINAL, encoding='utf-8')

    def assert_only(self, content: str) -> None:
        """Check the file, and that nothing is next to it."""
        self.assertEqual(self.source.read_text(encoding='utf-8'), content)
        self.assertEqual(list(self.directory.iterdir()), [self.source])

    def test_replaced(self) -> None:
        """A write leaves the new content and no temporary."""
        write_atomically(self.source, '[]')

        self.assert_only('[]')

    def test_failure_keeps_the_file(self) -> None:
        """A write failing in the middle keeps the previous content."""
        with self.assertRaises(UnicodeError):
            write_atomically(self.source, self.UNENCODABLE)

        self.assert_only(self.ORIGINAL)

    def test_full_disk_keeps_the_file(self) -> None:
        """A disk that cannot take it all keeps the previous content."""
        with (
                patch(
                    'term_timer.in_out.os.fsync',
                    side_effect=OSError(errno.ENOSPC, 'full'),
                ),
                self.assertRaises(OSError),
        ):
            write_atomically(self.source, '[]')

        self.assert_only(self.ORIGINAL)

    def test_on_the_disk_before_the_renaming(self) -> None:
        """A power cut never finds a name without its content."""
        steps: list[str] = []
        with (
                patch(
                    'term_timer.in_out.os.fsync',
                    side_effect=lambda _: steps.append(
                        self.source.read_text('utf-8'),
                    ),
                ),
        ):
            write_atomically(self.source, '[]')

        # The content, then the directory
        self.assertEqual(steps, [self.ORIGINAL, '[]'])

    def test_symbolic_link(self) -> None:
        """The file a link points to is replaced, not the link."""
        elsewhere = self.directory / 'keep'
        elsewhere.mkdir()
        target = elsewhere / 'cstimer.json'
        target.write_text(self.ORIGINAL, encoding='utf-8')
        link = self.directory / '3x3x3-cstimer.json'
        link.symlink_to('keep/cstimer.json')

        write_atomically(link, '[]')

        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_text(encoding='utf-8'), '[]')
        self.assertEqual(list(elsewhere.iterdir()), [target])
