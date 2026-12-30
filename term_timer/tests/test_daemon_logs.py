"""Tests for the log of a process going through midnight."""
import asyncio
import logging
import tempfile
import unittest
from contextlib import redirect_stderr
from datetime import date
from datetime import datetime
from io import StringIO
from pathlib import Path
from unittest.mock import Mock
from unittest.mock import patch

from term_timer import panic
from term_timer.daemon import __main__ as process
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

    def test_day_without_a_stream(self) -> None:
        """A file never written to has nothing to close at midnight."""
        handler = DailyFileHandler(self.directory, BEFORE)
        self.addCleanup(handler.close)
        handler.close()
        handler.stream = None
        record = logging.LogRecord(
            'test', logging.INFO, '', 0, 'second', None, None,
        )
        record.created = datetime(2027, 1, 1, 0, 0, 1).timestamp()  # ruff: ignore[call-datetime-without-tzinfo]
        handler.emit(record)

        self.assertEqual(handler.day, AFTER)
        self.assertEqual(self.content(BEFORE), '')
        self.assertEqual(self.content(AFTER), 'second\n')


class TestProcess(unittest.TestCase):
    """The process of the daemon, from its lock to its last line."""

    def setUp(self) -> None:
        """Keep the lock and the log of the user out of it."""
        self.lock = Mock()
        self.log = Mock()
        for name, value in (('DaemonLock', self.lock), ('DaemonLog', self.log)):
            patcher = patch.object(process, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_running_already(self) -> None:
        """A second daemon insists a little, then says there is one."""
        self.lock.acquire.return_value = False
        with (
                patch.object(process, 'LOCK_DELAY', 0),
                redirect_stderr(StringIO()) as error,
        ):
            self.assertEqual(process.main(), process.ALREADY_RUNNING)
        self.assertEqual(self.lock.acquire.call_count, process.LOCK_ATTEMPTS)
        self.assertIn('running already', error.getvalue())
        self.log.start.assert_not_called()

    def test_crash(self) -> None:
        """A crash is logged, the log closed and the lock given back."""
        self.lock.acquire.return_value = True
        with (
                patch.object(process, 'SettingsReader'),
                patch.object(process, 'serve', side_effect=OSError('No')),
                self.assertLogs('term_timer.daemon', 'ERROR') as log,
                self.assertRaises(OSError),
        ):
            process.main()
        self.assertIn('The daemon crashed', log.output[0])
        self.log.stop.assert_called_once_with()
        self.lock.release.assert_called_once_with()

    def test_new_day(self) -> None:
        """The change of day is looked for as long as it runs."""
        self.log.roll.side_effect = [False, True, asyncio.CancelledError]
        with (
                patch.object(process, 'HOUSEKEEPING_DELAY', 0),
                self.assertLogs('term_timer.daemon', 'INFO') as log,
                self.assertRaises(asyncio.CancelledError),
        ):
            asyncio.run(process.keep_house(self.log))
        self.assertEqual(len(log.output), 1)
        self.assertIn('A new day', log.output[0])

    def test_never_started(self) -> None:
        """A log whose handler is gone is stopped all the same."""
        log = DaemonLog()
        listener = Mock(handlers=())
        log.listener = listener
        log.handler = None
        log.stop()
        listener.stop.assert_called_once_with()
        self.assertIsNone(log.listener)
