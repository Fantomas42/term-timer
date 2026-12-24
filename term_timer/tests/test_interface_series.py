"""Tests for the names of the averages and of the records."""
import unittest

from term_timer.interface.series import record_name
from term_timer.interface.series import series_label


class TestSeriesLabel(unittest.TestCase):
    """An average has a name."""

    def test_labels(self) -> None:
        """Whatever its kind and its size."""
        self.assertEqual(series_label('ao5'), 'Ao5')
        self.assertEqual(series_label('mo3'), 'Mo3')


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


if __name__ == '__main__':
    unittest.main()
