"""Tests for importers."""
import json
import tempfile
import unittest
from pathlib import Path

from term_timer.importers import Importer
from term_timer.solve import SolveData


class TestImporterTimeToNs(unittest.TestCase):
    """Tests for the parsing of the csTimer CSV times."""

    def test_centiseconds(self) -> None:
        """Two decimals are centiseconds."""
        self.assertEqual(Importer.time_to_ns('12.29'), 12_290_000_000)

    def test_milliseconds(self) -> None:
        """Three decimals are milliseconds, not extra centiseconds."""
        self.assertEqual(Importer.time_to_ns('12.345'), 12_345_000_000)

    def test_tenths(self) -> None:
        """A single decimal is tenths of a second."""
        self.assertEqual(Importer.time_to_ns('12.5'), 12_500_000_000)

    def test_minutes_exact(self) -> None:
        """Minutes are added without any float truncation."""
        self.assertEqual(Importer.time_to_ns('1:05.07'), 65_070_000_000)

    def test_hours(self) -> None:
        """A time of an hour or more is parsed."""
        self.assertEqual(
            Importer.time_to_ns('1:02:03.45'), 3_723_450_000_000,
        )

    def test_no_fraction(self) -> None:
        """A time without decimals is whole seconds."""
        self.assertEqual(Importer.time_to_ns('12'), 12_000_000_000)

    def test_cstimer_csv(self) -> None:
        """A csTimer CSV line keeps its exact time and penalty."""
        data = [
            'No.;Time;Comment;Scramble;Date;P.1',
            "1;12.345+;;R U R' U';2025-01-02 03:04:05;12.345",
        ]

        solves = Importer().cstimer_csv(data)

        self.assertEqual(len(solves), 1)
        self.assertEqual(solves[0]['time'], 12_345_000_000)
        self.assertEqual(solves[0]['flag'], '+2')

    def test_cstimer_csv_quoted_fields(self) -> None:
        """A comment quoted for its ``;`` or its newline stays whole."""
        text = (
            'No.;Time;Comment;Scramble;Date;P.1\r\n'
            '1;12.34;"lent; pause";R U F;2026-11-20 10:00:00;12.34\r\n'
            '2;13.50;"deux\nlignes ""ok""";R U F;2026-11-20 10:01:00;13.50'
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'csTimerExport_20261120.csv'
            path.write_bytes(text.encode())
            solves = Importer().read_file(path) or []

        self.assertEqual(
            [solve['comment'] for solve in solves],
            ['lent; pause', 'deux\nlignes "ok"'],
        )
        self.assertEqual(
            [solve['time'] for solve in solves],
            [12_340_000_000, 13_500_000_000],
        )

    def test_cstimer_csv_file_with_line_endings(self) -> None:
        """A file joined by CRLF, as csTimer exports it, is imported."""
        lines = [
            'No.;Time;Comment;Scramble;Date;P.1',
            "1;12.34;;R U R' U';2025-01-02 03:04:05;12.34",
            "2;13.50;;R U R' U';2025-01-02 03:05:05;13.50",
        ]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'csTimerExport_20250102.csv'
            path.write_bytes('\r\n'.join(lines).encode())
            solves = Importer().read_file(path) or []

        self.assertEqual(
            [solve['time'] for solve in solves],
            [12_340_000_000, 13_500_000_000],
        )


class TestImporterCstimerPhases(unittest.TestCase):
    """Tests for the csTimer solves timed in several phases."""

    def test_cstimer_json_multi_phase(self) -> None:
        """A solve of three phases keeps its total time."""
        data = {
            'session1': [[[0, 15230, 9100, 4000], 'R U F', '', 1732000000]],
            'properties': {'sessionData': json.dumps({'1': {'opt': {}}})},
        }

        solves = Importer.cstimer_json(data)

        self.assertEqual(len(solves), 1)
        self.assertEqual(solves[0]['time'], 15_230_000_000)
        self.assertNotIn('flag', solves[0])

    def test_cstimer_json_multi_phase_penalty(self) -> None:
        """The penalty of a solve of several phases is kept."""
        data = {
            'session1': [[[2000, 15230, 9100], 'R U F', '', 1732000000]],
            'properties': {'sessionData': json.dumps({'1': {'opt': {}}})},
        }

        solves = Importer.cstimer_json(data)

        self.assertEqual(solves[0]['time'], 15_230_000_000)
        self.assertEqual(solves[0]['flag'], '+2')

    def test_cstimer_csv_multi_phase(self) -> None:
        """The time is the sum of the phases, not the first one."""
        data = [
            'No.;Time;Comment;Scramble;Date;P.1;P.2;P.3',
            '1;15.23;;R U F;2026-11-20 10:00:00;4.00;5.10;6.13',
            '2;DNF(16.00);;R U F;2026-11-20 10:01:00;4.50;5.50;6.00',
        ]

        solves = Importer().cstimer_csv(data)

        self.assertEqual(
            [solve['time'] for solve in solves],
            [15_230_000_000, 16_000_000_000],
        )
        self.assertEqual(
            [solve.get('flag') for solve in solves], [None, 'DNF'],
        )

    def test_cstimer_csv_mixed_phases(self) -> None:
        """A solve of one phase leaves the other columns empty."""
        data = [
            'No.;Time;Comment;Scramble;Date;P.1;P.2;P.3',
            '1;12.34+;;R U F;2026-11-20 10:00:00;12.34;;',
        ]

        solves = Importer().cstimer_csv(data)

        self.assertEqual(solves[0]['time'], 12_340_000_000)
        self.assertEqual(solves[0]['flag'], '+2')

    def test_cstimer_json_did_not_finish(self) -> None:
        """A DNF is kept, and so are the moves of a smart cube."""
        data = {
            'session1': [
                [[-1, 15230], 'R U F', 'oups', 1732000000,
                 ["R@0 U'@200", '333']],
            ],
            'properties': {'sessionData': json.dumps({'1': {'opt': {}}})},
        }

        solves = Importer.cstimer_json(data)

        self.assertEqual(solves[0]['flag'], 'DNF')
        self.assertEqual(solves[0]['comment'], 'oups')
        self.assertEqual(solves[0]['moves'], "R@0 U'@200")

    def test_cstimer_json_sessions(self) -> None:
        """An empty session, or one of another puzzle, is left out."""
        solve = [[0, 15230], 'R U F', '', 1732000000]
        data = {
            'session1': [],
            'session2': [solve],
            'session3': [solve],
            'properties': {
                'sessionData': json.dumps({
                    '1': {}, '2': {'opt': {'scrType': 'pyrm'}}, '3': {},
                }),
            },
        }

        self.assertEqual(len(Importer.cstimer_json(data)), 1)


class TestImporterCubeast(unittest.TestCase):
    """Tests for the solves of Cubeast."""

    header = 'id,date,dnf,time\n'

    @staticmethod
    def line(date: str, dnf: str, moves: str) -> str:
        """
        Spell a solve as Cubeast does.

        Returns:
            Its line.

        """
        fields = [''] * 20
        fields[1] = f'{ date } UTC'
        fields[2] = dnf
        fields[3] = '15230'
        fields[6] = 'GAN12'
        fields[14] = moves
        fields[16] = 'lent'
        fields[19] = 'R U F'

        return f'{ ",".join(fields) }\n'

    @staticmethod
    def read(name: str, content: str) -> list[SolveData] | None:
        """
        Read a file.

        Returns:
            Its solves, None when its format is unknown.

        """
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / name
            path.write_text(content, encoding='utf-8')
            return Importer().read_file(path)

    def test_file(self) -> None:
        """The solves come oldest first, their moves being dated."""
        solves = self.read('cubeast.csv', ''.join([
            self.header,
            self.line('2026-11-20 10:01:00', 'true', ''),
            self.line('2026-11-20 10:00:00', 'false', "R[0] U'[200] "),
        ])) or []

        self.assertEqual(
            [solve.get('flag') for solve in solves], [None, 'DNF'],
        )
        self.assertEqual(solves[0]['time'], 15_230_000_000)
        self.assertEqual(solves[0]['moves'], "R@0 U'@200")
        self.assertEqual(solves[0]['device'], 'GAN12')
        self.assertEqual(solves[0]['comment'], 'lent')
        self.assertEqual(solves[0]['scramble'], 'R U F')

    def test_json_file(self) -> None:
        """An export of csTimer is known by its extension."""
        content = json.dumps({
            'session1': [[[0, 15230], 'R U F', '', 1732000000]],
            'properties': {'sessionData': json.dumps({'1': {}})},
        })

        self.assertEqual(len(self.read('export.txt', content) or []), 1)

    def test_unknown_format(self) -> None:
        """What nobody knows is told apart from an empty export."""
        self.assertIsNone(self.read('export.csv', 'a,b\n1,2\n'))
        self.assertIsNone(self.read('export.xml', '<a/>'))
