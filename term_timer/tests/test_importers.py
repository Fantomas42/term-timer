"""Tests for importers."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from term_timer.importers import Importer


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
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = Importer().import_file(str(path))

        self.assertEqual(code, 0)
        solves = json.loads(out.getvalue())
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
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = Importer().import_file(str(path))

        self.assertEqual(code, 0)
        self.assertEqual(
            [solve['time'] for solve in json.loads(out.getvalue())],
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
