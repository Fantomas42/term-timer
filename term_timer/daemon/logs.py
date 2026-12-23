"""
Log of the daemon, one file per day whatever it lives through.

The commands of version 1 name their file once, when they start: right
for a session, wrong for a process running for weeks.
"""
import atexit
import logging
import logging.handlers
import queue
from collections.abc import Callable
from datetime import UTC
from datetime import date
from datetime import datetime
from pathlib import Path
from typing import Final
from typing import override

from term_timer import panic
from term_timer.config import DEBUG
from term_timer.constants import LOGGING_DIRECTORY

PREFIX: Final = 'daemon'

FORMAT: Final = (
    '%(asctime)s.%(msecs)03d %(levelname).1s '
    '%(name)-32s %(funcName)s:%(lineno)d %(message)s'
)

# At DEBUG, this library writes every frame down, tokens included. At
# INFO, it repeats what the daemon says of its connections
QUIET_LOGGERS: Final = ('websockets',)


def daily_path(directory: Path, day: date) -> Path:
    """
    Name the file of a day.

    Args:
        directory: Where the logs are.
        day: The day.

    Returns:
        Path of the file.

    """
    return directory / f'{ PREFIX }-{ day.isoformat() }.log'


class DailyFileHandler(logging.FileHandler):
    """Handler changing of file with the date of the records."""

    def __init__(self, directory: Path, day: date) -> None:
        """
        Open the file of a day.

        Args:
            directory: Where the logs are.
            day: The day.

        """
        super().__init__(daily_path(directory, day), encoding='utf-8')

        self.directory = directory
        self.day = day

    @override
    def emit(self, record: logging.LogRecord) -> None:
        """
        Write a record in the file of its day.

        Args:
            record: The record to write.

        """
        day = datetime.fromtimestamp(record.created, UTC).astimezone().date()

        # Never back: threads may emit around midnight in any order
        if day > self.day:
            self.day = day
            self.baseFilename = str(daily_path(self.directory, day))
            if self.stream is not None:
                self.stream.close()
                self.stream = None  # type: ignore[assignment]

        super().emit(record)


class DaemonLog:
    """The log of the daemon, and the panic keys writing in it."""

    def __init__(
            self,
            directory: Path = LOGGING_DIRECTORY,
            today: Callable[[], date] = date.today,
    ) -> None:
        """
        Prepare the log, nothing being written yet.

        Args:
            directory: Where the logs are.
            today: How to know the date.

        """
        self.directory = directory
        self.today = today
        self.day = today()
        self.listener: logging.handlers.QueueListener | None = None
        self.handler: logging.Handler | None = None

    def start(self) -> None:
        """
        Write the records down, from a thread of its own.

        Unlike in version 1, the log is always on: nobody watches the
        screen of a daemon.
        """
        level = logging.DEBUG if DEBUG else logging.INFO

        handler = DailyFileHandler(self.directory, self.day)
        handler.setFormatter(logging.Formatter(FORMAT, '%H:%M:%S'))

        records: queue.Queue[logging.LogRecord] = queue.Queue()
        self.handler = logging.handlers.QueueHandler(records)
        self.handler.setLevel(level)

        root = logging.getLogger()
        root.setLevel(level)
        root.addHandler(self.handler)
        for name in QUIET_LOGGERS:
            logging.getLogger(name).setLevel(logging.WARNING)

        self.listener = logging.handlers.QueueListener(records, handler)
        self.listener.start()
        atexit.register(self.stop)

        panic.install_panic(daily_path(self.directory, self.day))

    def roll(self) -> bool:
        """
        Aim the panic keys at the file of the day.

        The records find their file by themselves. The panic keys hold
        theirs open, and may only be armed from the main thread: this is
        called there, regularly.

        Returns:
            True when the day changed.

        """
        day = self.today()
        if day == self.day:
            return False

        self.day = day

        former = panic.panic_stream
        panic.install_panic(daily_path(self.directory, day))
        if former is not None and former is not panic.panic_stream:
            former.close()

        return True

    def stop(self) -> None:
        """Write the last records, and close the file."""
        if self.listener is None:
            return

        atexit.unregister(self.stop)
        self.listener.stop()
        for handler in self.listener.handlers:
            handler.close()
        self.listener = None

        if self.handler is not None:
            logging.getLogger().removeHandler(self.handler)
            self.handler = None
