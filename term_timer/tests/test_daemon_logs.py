"""Tests for the log of a process going through midnight."""
import logging
import tempfile
import unittest
from datetime import date
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from term_timer import panic
from term_timer.daemon.logs import DaemonLog
from term_timer.daemon.logs import DailyFileHandler

BEFORE = date(2026, 12, 31)
AFTER = date(2027, 1, 1)


class TestDaemonLog(unittest.TestCase):
    """Each day has its file."""

    def setUp(self) -> None:
        """Prepare a directory, and let the records through."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

        root = logging.getLogger()
        self.addCleanup(logging.disable, root.manager.disable)
        self.addCleanup(root.setLevel, root.level)
        logging.disable(logging.NOTSET)

    def content(self, day: date) -> str:
        """
        Read the file of a day.

        Returns:
            Its content, empty when there is none.

        """
        path = self.directory / f'daemon-{ day }.log'

        return path.read_text('utf-8') if path.exists() else ''

    def test_records_around_midnight(self) -> None:
        """A record goes in the file of its day, late ones aside."""
        handler = DailyFileHandler(self.directory, BEFORE)
        self.addCleanup(handler.close)

        for message, moment in (
                ('first', datetime(2026, 12, 31, 23, 59, 59)),  # ruff: ignore[call-datetime-without-tzinfo]
                ('second', datetime(2027, 1, 1, 0, 0, 1)),  # ruff: ignore[call-datetime-without-tzinfo]
                ('late', datetime(2026, 12, 31, 23, 59, 58)),  # ruff: ignore[call-datetime-without-tzinfo]
        ):
            record = logging.LogRecord(
                'test', logging.INFO, '', 0, message, None, None,
            )
            record.created = moment.timestamp()
            handler.handle(record)

        self.assertEqual(self.content(BEFORE), 'first\n')
        self.assertEqual(self.content(AFTER), 'second\nlate\n')

    def test_log(self) -> None:
        """What the daemon says is written once it is stopped."""
        log = DaemonLog(self.directory)
        with patch.object(panic, 'DEBUG', new=False):
            log.start()
        logging.getLogger('term_timer.daemon').info('Listening')
        logging.getLogger('websockets.server').debug('token')
        log.stop()
        log.stop()

        content = self.content(log.day)
        self.assertIn('term_timer.daemon', content)
        self.assertIn('Listening', content)
        self.assertNotIn('token', content)

    def test_panic_keys_follow(self) -> None:
        """A report asked for after midnight goes in the new file."""
        days = [BEFORE]
        log = DaemonLog(self.directory, lambda: days[-1])

        def install(path: Path) -> None:
            panic.panic_stream = path.open('a', encoding='utf-8')

        with (
                patch.object(panic, 'install_panic', install),
                patch.object(panic, 'panic_stream', None),
                patch('faulthandler.dump_traceback'),
        ):
            log.start()
            former = panic.panic_stream
            self.assertFalse(log.roll())
            panic.report('before')

            days.append(AFTER)
            self.assertTrue(log.roll())
            panic.report('after')
            log.stop()

            self.assertTrue(former and former.closed)
            if panic.panic_stream is not None:
                panic.panic_stream.close()

        self.assertIn('PANIC before', self.content(BEFORE))
        self.assertNotIn('PANIC after', self.content(BEFORE))
        self.assertIn('PANIC after', self.content(AFTER))
