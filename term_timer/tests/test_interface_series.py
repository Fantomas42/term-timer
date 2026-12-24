"""Tests for the SeriesReporter rolling-average rendering mixin."""
import unittest

from rich.console import Console as RichConsole

from term_timer.interface.series import SeriesReporter
from term_timer.interface.series import record_name


class TestSeriesStyle(unittest.TestCase):
    """Tests for SeriesReporter.series_style."""

    def test_known_token(self) -> None:
        """A token with a dedicated theme style keeps it."""
        self.assertEqual(SeriesReporter.series_style('ao5'), 'ao5')

    def test_preset_token(self) -> None:
        """A csTimer preset token now has a dedicated style."""
        self.assertEqual(SeriesReporter.series_style('ao50'), 'ao50')

    def test_unknown_token_falls_back(self) -> None:
        """A token without a dedicated style uses the fallback."""
        self.assertEqual(SeriesReporter.series_style('ao7'), 'average')


class TestSeriesLabel(unittest.TestCase):
    """Tests for SeriesReporter.series_label."""

    def test_average_label(self) -> None:
        """An average label capitalises the kind."""
        self.assertEqual(SeriesReporter.series_label('ao', 5), 'Ao5')

    def test_mean_label(self) -> None:
        """A mean label capitalises the kind."""
        self.assertEqual(SeriesReporter.series_label('mo', 3), 'Mo3')


class TestSeriesLine(unittest.TestCase):
    """The averages of an attempt, on its line."""

    def test_line(self) -> None:
        """The delta comes first, and the suffix last."""
        averages = [('mo', 3, 2 * 10 ** 9), ('ao', 7, 3 * 10 ** 9)]
        line = SeriesReporter.series_line(10 ** 9, averages, suffix='TREND')
        self.assertIn('[mo3]Mo3 00:02.000', line)
        self.assertIn('[average]Ao7 00:03.000', line)
        self.assertTrue(line.endswith(' TREND'))
        self.assertFalse(
            SeriesReporter.series_line(10 ** 9, averages).endswith(' '),
        )


class TestRecordName(unittest.TestCase):
    """A record has a name and an emoji."""

    def test_names(self) -> None:
        """An average nobody thought of has an emoji all the same."""
        for kind, name in (
                ('single', ('🚀', 'New PB!')), ('ao5', ('💥', 'Best Ao5')),
                ('mo3', ('✨', 'Best Mo3')),
        ):
            with self.subTest(kind):
                self.assertEqual(record_name(kind), name)


class TestPrintRecord(unittest.TestCase):
    """A record is celebrated by its name."""

    def test_records(self) -> None:
        """The single and each average have a line."""
        for kind, label in (
                ('single', 'New PB!'), ('mo3', 'Best Mo3'),
                ('ao1000', 'Best Ao1000'),
        ):
            with self.subTest(kind):
                reporter = SeriesReporter()
                reporter.console = RichConsole(record=True, width=80)
                reporter.counter = 6
                reporter.print_record(kind, 10 ** 9, 2 * 10 ** 9)
                output = reporter.console.export_text()
                self.assertIn(label, output)
                self.assertIn('00:01.000', output)
