"""Tests for the asynchronous logging configuration."""
import asyncio
import contextlib
import io
import logging
import logging.handlers
import os
import queue
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from term_timer import __version__
from term_timer import logger as logger_module
from term_timer.logger import LOGGING_CONF
from term_timer.logger import LOGGING_FILE
from term_timer.logger import LOGGING_PATH
from term_timer.logger import BleakInitialPropertiesFilter
from term_timer.logger import GattValueSignalFilter
from term_timer.logger import configure_logging
from term_timer.logger import shutdown_logging
from term_timer.logger import spawn

GATT_VALUE_BODY: list[object] = [
    'org.bluez.GattCharacteristic1',
    {'Value': b'\x01\x02\x03'},
    [],
]

CONNECTED_BODY: list[object] = [
    'org.bluez.Device1',
    {'Connected': True},
    [],
]


class RecordCollector(logging.Handler):
    """Logging handler keeping the records it is given."""

    def __init__(self) -> None:
        """Initialize the handler with an empty list of records."""
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        """
        Store the record instead of writing it.

        Args:
            record: The log record to keep.

        """
        self.records.append(record)


class ConfigureLoggingTestCase(unittest.TestCase):
    """Tests for configure_logging and shutdown_logging."""

    def setUp(self) -> None:
        """Save the state of the root logger and prepare a log file."""
        root_logger = logging.getLogger()
        self.root_handlers = root_logger.handlers[:]
        self.root_level = root_logger.level

        self.directory = tempfile.TemporaryDirectory()
        self.log_path = Path(self.directory.name) / 'term-timer.log'

    def tearDown(self) -> None:
        """Restore the root logger and remove the log file."""
        shutdown_logging()

        root_logger = logging.getLogger()
        for handler in root_logger.handlers:
            handler.close()
        root_logger.handlers = self.root_handlers
        root_logger.setLevel(self.root_level)

        self.directory.cleanup()

    def configure(self, level: str = 'DEBUG') -> None:
        """
        Run configure_logging in debug mode on a temporary log file.

        Args:
            level: Level given to the file handler.

        """
        file_config = LOGGING_CONF['handlers']['fileHandler']  # type: ignore[index]

        with mock.patch.object(logger_module, 'DEBUG', new=True), \
             mock.patch.dict(file_config,
                             {'filename': self.log_path, 'level': level}):
            configure_logging()

    def test_configure_logging_stores_the_listener(self) -> None:
        """The listener is reachable from the module after configuration."""
        self.configure()

        self.assertIsNotNone(logger_module.log_listener)

    def test_configure_logging_queues_the_records(self) -> None:
        """The root logger dispatches to the queue handler only."""
        self.configure()

        handlers = logging.getLogger().handlers

        self.assertEqual(len(handlers), 1)
        self.assertIsInstance(handlers[0], logging.handlers.QueueHandler)

    def test_configure_logging_carries_the_handler_level(self) -> None:
        """The queue handler is given the level of the file handler."""
        self.configure(level='WARNING')

        handler = logging.getLogger().handlers[0]

        self.assertEqual(handler.level, logging.WARNING)

    def test_configure_logging_honours_the_handler_level(self) -> None:
        """A record below the level of the file handler is not written."""
        self.configure(level='WARNING')

        logger = logging.getLogger('term_timer.tests.logger')
        logger.info('below the level')
        logger.warning('above the level')

        shutdown_logging()
        content = self.log_path.read_text()

        self.assertNotIn('below the level', content)
        self.assertIn('above the level', content)

    def test_configure_logging_filters_upstream_of_the_queue(self) -> None:
        """The filters sit on the queue handler, not on the file one."""
        self.configure()

        queue_handler = logging.getLogger().handlers[0]
        listener = logger_module.log_listener
        if listener is None:
            self.fail('The listener has not been stored')

        self.assertEqual(
            [type(handler_filter) for handler_filter in queue_handler.filters],
            [GattValueSignalFilter, BleakInitialPropertiesFilter],
        )
        self.assertEqual(listener.handlers[0].filters, [])

    def test_configure_logging_drops_the_initial_properties(self) -> None:
        """The dump of every D-Bus object never reaches the file."""
        self.configure()

        logging.getLogger('bleak.backends.bluezdbus.manager').debug(
            'initial properties: %s', {'/org/bluez/hci0': 'a very long dump'},
        )

        shutdown_logging()

        self.assertNotIn('a very long dump', self.log_path.read_text())

    def test_configure_logging_drops_the_gatt_values_only(self) -> None:
        """A value notification is dropped, the life cycle is written."""
        self.configure()

        logger = logging.getLogger('bleak.backends.bluezdbus.manager')
        for body in (GATT_VALUE_BODY, CONNECTED_BODY):
            logger.debug(
                'received D-Bus signal: %s.%s (%s): %s',
                'org.freedesktop.DBus.Properties', 'PropertiesChanged',
                '/org/bluez/hci0/dev_F7_32_D0_D2_02_EE', body,
            )

        shutdown_logging()
        content = self.log_path.read_text()

        self.assertNotIn('GattCharacteristic1', content)
        self.assertIn('Connected', content)

    def test_configure_logging_formats_with_the_context(self) -> None:
        """A line carries the milliseconds, the thread and the caller."""
        self.configure()

        listener = logger_module.log_listener
        if listener is None:
            self.fail('The listener has not been stored')

        record = logging.LogRecord(
            'term_timer.bluetooth.interface', logging.DEBUG,
            '/term_timer/bluetooth/interface.py', 194,
            'Event %s', ('MOVE clock=1856234',), None,
            'notification_handler',
        )

        self.assertRegex(
            listener.handlers[0].format(record),
            r'^\d{2}:\d{2}:\d{2}\.\d{3} D '
            r'term_timer\.bluetooth\.interface\s+'
            r'notification_handler:194 Event MOVE clock=1856234$',
        )

    def test_configure_logging_opens_the_session(self) -> None:
        """The header tells which run the records that follow belong to."""
        self.configure()

        shutdown_logging()
        content = self.log_path.read_text()

        self.assertIn(f'Term Timer { __version__ } started on ', content)
        self.assertIn(f'pid { os.getpid() }', content)

    def test_shutdown_logging_stops_the_listener(self) -> None:
        """Shutting down joins the listener thread and forgets it."""
        self.configure()

        listener = logger_module.log_listener
        if listener is None:
            self.fail('The listener has not been stored')

        thread = listener._thread  # ruff: ignore[private-member-access]
        if thread is None:
            self.fail('The listener thread has not been started')

        shutdown_logging()

        self.assertIsNone(logger_module.log_listener)
        self.assertFalse(thread.is_alive())

    def test_no_file_handler(self) -> None:
        """Without a file to write to, no queue is put in front of it."""
        with (
                mock.patch.object(logger_module, 'DEBUG', new=True),
                mock.patch.object(logger_module, 'log_listener', None),
                mock.patch('logging.config.dictConfig'),
                mock.patch('logging.getHandlerByName', return_value=None),
        ):
            configure_logging()

            self.assertIsNone(logger_module.log_listener)


class LoggingPathTestCase(unittest.TestCase):
    """Tests for the file the records are written to."""

    def test_logging_file_is_dated(self) -> None:
        """One file per date bounds a log nothing else ever bounded."""
        self.assertRegex(LOGGING_FILE, r'^term-timer-\d{4}-\d{2}-\d{2}\.log$')
        self.assertIn(
            datetime.now().strftime('%Y-%m-%d'),  # ruff: ignore[call-datetime-now-without-tzinfo]
            LOGGING_FILE,
        )

    def test_logging_path_is_the_one_configured(self) -> None:
        """The dated path is the one the file handler is given."""
        file_config = LOGGING_CONF['handlers']['fileHandler']  # type: ignore[index]

        self.assertEqual(file_config['filename'], LOGGING_PATH)


class ConfigureLoggingWithoutDebugTestCase(unittest.TestCase):
    """Tests for configure_logging outside of a debug session."""

    def setUp(self) -> None:
        """Save the state of the root logger."""
        root_logger = logging.getLogger()
        self.root_handlers = root_logger.handlers[:]
        self.root_level = root_logger.level

    def tearDown(self) -> None:
        """Enable logging again and restore the root logger."""
        # logging.disable is global to the process: left as it is, it
        # would silence every test running after this one
        logging.disable(logging.NOTSET)

        root_logger = logging.getLogger()
        root_logger.handlers = self.root_handlers
        root_logger.setLevel(self.root_level)

    @staticmethod
    def configure() -> None:
        """Run configure_logging outside of debug mode."""
        with mock.patch.object(logger_module, 'DEBUG', new=False):
            configure_logging()

    def test_configure_logging_silences_every_level(self) -> None:
        """No level is left enabled, up to and including critical."""
        self.configure()

        logger = logging.getLogger('term_timer.tests.logger')

        for level in (logging.DEBUG, logging.INFO, logging.WARNING,
                      logging.ERROR, logging.CRITICAL):
            with self.subTest(level=logging.getLevelName(level)):
                self.assertFalse(logger.isEnabledFor(level))

    def test_configure_logging_keeps_stderr_clean(self) -> None:
        """No record reaches the last resort handler on stderr."""
        self.configure()

        logger = logging.getLogger('term_timer.tests.logger')
        stderr = io.StringIO()

        with contextlib.redirect_stderr(stderr):
            try:
                int('not a number')
            except ValueError:
                logger.exception('Error in getch (Unix)')
            logger.critical('Cube is on fire')

        self.assertEqual(stderr.getvalue(), '')

    def test_configure_logging_starts_no_listener(self) -> None:
        """Nothing is set up to write anything anywhere."""
        self.configure()

        self.assertEqual(logging.getLogger().handlers, self.root_handlers)


class LogListenerTestCase(unittest.TestCase):
    """Tests for the listener consuming the queue."""

    def setUp(self) -> None:
        """Build a listener over a collecting handler."""
        self.queue: queue.Queue[logging.LogRecord] = queue.Queue()
        self.handler = RecordCollector()
        self.listener = logging.handlers.QueueListener(
            self.queue, self.handler,
        )

    def queue_records(self, count: int) -> None:
        """
        Push numbered records in the queue of the listener.

        Args:
            count: Number of records to push.

        """
        for index in range(count):
            self.queue.put(
                logging.LogRecord(
                    'term_timer', logging.INFO, __file__, index,
                    f'record {index}', None, None,
                ),
            )

    def collected(self) -> list[str]:
        """
        Return the messages handled by the collecting handler.

        Returns:
            The messages, in the order they were handled.

        """
        return [record.getMessage() for record in self.handler.records]

    def test_stop_handles_the_records_left_in_the_queue(self) -> None:
        """Stopping does not leave the last records behind."""
        self.queue_records(3)

        self.listener.start()
        self.listener.stop()

        self.assertEqual(
            self.collected(),
            ['record 0', 'record 1', 'record 2'],
        )
        self.assertTrue(self.queue.empty())

    def test_stop_on_an_empty_queue(self) -> None:
        """Stopping without a single record handles nothing."""
        self.listener.start()
        self.listener.stop()

        self.assertEqual(self.collected(), [])


class BleakInitialPropertiesFilterTestCase(unittest.TestCase):
    """Tests for the BleakInitialPropertiesFilter."""

    def setUp(self) -> None:
        """Build the filter under test."""
        self.filter = BleakInitialPropertiesFilter()

    @staticmethod
    def manager_record(message: str, *args: object) -> logging.LogRecord:
        """
        Build a record emitted by the bluezdbus manager of bleak.

        Args:
            message: Format string of the record, left unformatted.
            args: Arguments of the record.

        Returns:
            A record shaped like the ones of the bluezdbus manager.

        """
        return logging.LogRecord(
            'bleak.backends.bluezdbus.manager', logging.DEBUG,
            '/bleak/backends/bluezdbus/manager.py', 336,
            message, args, None, 'async_init',
        )

    def test_drops_the_initial_properties_dump(self) -> None:
        """Fifteen kilobytes of D-Bus objects, once per launch."""
        record = self.manager_record(
            'initial properties: %s',
            {'/org/bluez/hci0': {'org.bluez.Adapter1': {}}},
        )

        self.assertFalse(self.filter.filter(record))

    def test_keeps_the_other_records_of_the_manager(self) -> None:
        """Everything else the manager says is left alone."""
        record = self.manager_record(
            'received D-Bus signal: %s.%s (%s): %s',
            'org.freedesktop.DBus.Properties', 'PropertiesChanged',
            '/org/bluez/hci0', CONNECTED_BODY,
        )

        self.assertTrue(self.filter.filter(record))


class GattValueSignalFilterTestCase(unittest.TestCase):
    """Tests for the GattValueSignalFilter."""

    def setUp(self) -> None:
        """Build the filter under test."""
        self.filter = GattValueSignalFilter()

    @staticmethod
    def signal_record(
            *args: object,
            func: str = '_parse_msg',
    ) -> logging.LogRecord:
        """
        Build the record bleak emits for a received D-Bus signal.

        Args:
            args: Arguments of the record, the body coming last.
            func: Name of the function said to have emitted the record.

        Returns:
            A record shaped like the ones of the bluezdbus manager.

        """
        return logging.LogRecord(
            'bleak.backends.bluezdbus.manager', logging.DEBUG,
            '/bleak/backends/bluezdbus/manager.py', 926,
            'received D-Bus signal: %s.%s (%s): %s',
            args, None, func,
        )

    def test_drops_a_gatt_value_notification(self) -> None:
        """The payload of a cube notification is not worth writing."""
        record = self.signal_record(
            'org.freedesktop.DBus.Properties', 'PropertiesChanged',
            '/org/bluez/hci0/dev_F7/service0012/char0015', GATT_VALUE_BODY,
        )

        self.assertFalse(self.filter.filter(record))

    def test_keeps_the_connection_life_cycle(self) -> None:
        """The signals explaining a silent cube all go through."""
        bodies: dict[str, list[object]] = {
            'Connected': CONNECTED_BODY,
            'ServicesResolved': [
                'org.bluez.Device1', {'ServicesResolved': True}, [],
            ],
            'Notifying': [
                'org.bluez.GattCharacteristic1', {'Notifying': False}, [],
            ],
            'Discovering': [
                'org.bluez.Adapter1', {'Discovering': True}, [],
            ],
        }

        for name, body in bodies.items():
            with self.subTest(property=name):
                record = self.signal_record(
                    'org.freedesktop.DBus.Properties', 'PropertiesChanged',
                    '/org/bluez/hci0', body,
                )

                self.assertTrue(self.filter.filter(record))

    def test_keeps_a_written_characteristic(self) -> None:
        """What is sent to the cube is kept, it is low volume and useful."""
        record = logging.LogRecord(
            'bleak.backends.bluezdbus.client', logging.DEBUG,
            '/bleak/backends/bluezdbus/client.py', 856,
            'Write Characteristic %s | %s: %s',
            ('0000fff5-0000-1000-8000-00805f9b34fb', '/org/bluez', b'\x01'),
            None, 'write_gatt_char',
        )

        self.assertTrue(self.filter.filter(record))

    def test_keeps_the_records_of_another_shape(self) -> None:
        """Anything that is not a D-Bus body is left alone."""
        records = {
            'no argument': self.signal_record(),
            'body too short': self.signal_record(
                'signal', ['org.bluez.GattCharacteristic1'],
            ),
            'body not a list': self.signal_record(
                'signal', 'org.bluez.GattCharacteristic1',
            ),
            # A lone mapping is unwrapped by LogRecord and stored as is,
            # so record.args is not a tuple at all on this path
            'mapping arguments': logging.LogRecord(
                'term_timer', logging.DEBUG, __file__, 1,
                '%(Value)s', ({'Value': 'a mapping is not a body'},), None,
            ),
        }

        for name, record in records.items():
            with self.subTest(record=name):
                self.assertTrue(self.filter.filter(record))


class SpawnTestCase(unittest.IsolatedAsyncioTestCase):
    """Tests for spawn and the death report of a task."""

    def setUp(self) -> None:
        """Collect the records of the logger of the module."""
        self.collector = RecordCollector()

        self.logger = logging.getLogger(logger_module.__name__)
        self.logger_level = self.logger.level
        self.logger.setLevel(logging.DEBUG)
        self.logger.addHandler(self.collector)

        # A test case running before this one may have left the process
        # silenced by configure_logging outside of debug mode
        self.disable_level = logging.root.manager.disable
        logging.disable(logging.NOTSET)

    def tearDown(self) -> None:
        """Restore the logger of the module."""
        self.logger.removeHandler(self.collector)
        self.logger.setLevel(self.logger_level)

        logging.disable(self.disable_level)

    @property
    def deaths(self) -> list[logging.LogRecord]:
        """The death reports collected so far."""
        return [
            record
            for record in self.collector.records
            if record.levelno == logging.ERROR
        ]

    async def test_spawn_names_the_task(self) -> None:
        """The name is what a py-spy dump of a freeze displays."""
        task = spawn(asyncio.sleep(0), 'bluetooth-consumer')

        self.assertEqual(task.get_name(), 'bluetooth-consumer')

        await task

    async def test_spawn_returns_the_result(self) -> None:
        """The task stays a task: the call sites read result() on it."""
        async def answer() -> str:
            await asyncio.sleep(0)
            return 'q'

        task = spawn(answer(), 'getch-save')

        await task

        self.assertEqual(task.result(), 'q')
        self.assertEqual(self.deaths, [])

    async def test_spawn_reports_a_task_nobody_awaits(self) -> None:
        """
        The death of a task held for the session is reported at once.

        Asyncio only reports an unretrieved exception when the task is
        garbage collected, which never happens to the Bluetooth consumer:
        the reference is kept until the end of the session.
        """
        async def consumer() -> None:
            await asyncio.sleep(0)
            msg = 'queue is gone'
            raise RuntimeError(msg)

        task = spawn(consumer(), 'bluetooth-consumer')

        with contextlib.suppress(RuntimeError):
            await asyncio.wait([task])

        self.assertEqual(len(self.deaths), 1)

        record = self.deaths[0]

        self.assertEqual(
            record.getMessage(),
            "Task bluetooth-consumer died: RuntimeError('queue is gone')",
        )
        self.assertIsNotNone(record.exc_info)

    async def test_spawn_reports_what_wait_control_swallows(self) -> None:
        """
        An exception raised while being cancelled is reported too.

        wait_control cancels the tasks that lost the race and gathers
        them with return_exceptions, which drops whatever they raise on
        their way out.
        """
        async def dirty_cleanup() -> str:
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                msg = 'terminal restore failed'
                raise RuntimeError(msg) from None
            return ''

        async def winner() -> str:
            await asyncio.sleep(0)
            return 'q'

        tasks: list[asyncio.Task[str]] = [
            spawn(dirty_cleanup(), 'getch-start'),
            spawn(winner(), 'event-solve-started'),
        ]

        _done, pending = await asyncio.wait(
            tasks, return_when=asyncio.FIRST_COMPLETED,
        )

        for task in pending:
            task.cancel()

        await asyncio.gather(*pending, return_exceptions=True)

        self.assertEqual(len(self.deaths), 1)
        self.assertEqual(
            self.deaths[0].getMessage(),
            "Task getch-start died: "
            "RuntimeError('terminal restore failed')",
        )

    async def test_spawn_stays_silent_on_a_cancellation(self) -> None:
        """A task cancelled on purpose is not a death, and says nothing."""
        task = spawn(asyncio.sleep(10), 'getch-stop')

        task.cancel()

        await asyncio.gather(task, return_exceptions=True)

        self.assertTrue(task.cancelled())
        self.assertEqual(self.deaths, [])
