"""How the daemon of a directory is found, and kept alone in it."""
import json
from dataclasses import asdict
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from typing import Final

try:
    import fcntl
except ImportError:  # pragma: no cover
    # Windows has no flock: two daemons are not kept apart there
    fcntl = None  # type: ignore[assignment]

from term_timer.constants import TT_DIRECTORY
from term_timer.in_out import write_atomically
from term_timer.protocol.frames import VERSION

DAEMON_FILE: Final = 'daemon.json'

LOCK_FILE: Final = 'daemon.lock'


@dataclass(frozen=True)
class DaemonAddress:
    """
    What a client needs to know to talk to the daemon.

    Attributes:
        pid: Process of the daemon.
        port: Port it listens on, on ``127.0.0.1``.
        token: Secret asked for in the ``hello``.
        version: Version of term-timer it runs.
        started: Epoch second of its start.
        v: Version of the protocol it speaks.

    """

    pid: int
    port: int
    token: str
    version: str
    started: float
    v: int = VERSION

    @property
    def url(self) -> str:
        """Address to connect to."""
        return f'ws://127.0.0.1:{ self.port }/'


def write_address(
        address: DaemonAddress, directory: Path = TT_DIRECTORY,
) -> None:
    """
    Say where the daemon listens, to its owner alone.

    Args:
        address: Where it listens.
        directory: Home of the daemon.

    """
    # The temporary file is made readable by its owner alone, and the
    # renaming keeps it so: the token is never exposed, even briefly
    write_atomically(
        directory / DAEMON_FILE, json.dumps(asdict(address), indent=2),
    )


def read_address(directory: Path = TT_DIRECTORY) -> DaemonAddress | None:
    """
    Find where the daemon listens.

    Args:
        directory: Home of the daemon.

    Returns:
        Where it says it listens, None when it does not. A daemon killed
        leaves its file behind: only a connection tells.

    """
    try:
        data = json.loads(
            (directory / DAEMON_FILE).read_text(encoding='utf-8'),
        )
        return DaemonAddress(
            pid=int(data['pid']),
            port=int(data['port']),
            token=str(data['token']),
            version=str(data['version']),
            started=float(data['started']),
            v=int(data['v']),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def remove_address(token: str, directory: Path = TT_DIRECTORY) -> None:
    """
    Stop saying where a daemon listens.

    Args:
        token: Token of the daemon stopping. The file of another one is
            left alone.
        directory: Home of the daemon.

    """
    address = read_address(directory)

    if address is not None and address.token == token:
        (directory / DAEMON_FILE).unlink(missing_ok=True)


class DaemonLock:
    """
    Reservation of a directory by a single daemon.

    The lock belongs to the process, not to the file: a daemon killed
    releases it, and nothing is left to clean.
    """

    def __init__(self, directory: Path = TT_DIRECTORY) -> None:
        """
        Prepare a lock, not taken yet.

        Args:
            directory: Home of the daemon.

        """
        self.path = directory / LOCK_FILE
        self.file: BinaryIO | None = None

    def acquire(self) -> bool:
        """
        Take the directory.

        Returns:
            False when another daemon holds it.

        """
        lock = self.path.open('ab')

        if fcntl is not None:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                lock.close()
                return False

        self.file = lock

        return True

    def release(self) -> None:
        """Let the directory go."""
        if self.file is not None:
            self.file.close()
            self.file = None

    @property
    def free(self) -> bool:
        """Tell whether no daemon holds the directory."""
        probe = DaemonLock(self.path.parent)
        if not probe.acquire():
            return False

        probe.release()

        return True
