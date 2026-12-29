"""Frames of the protocol: their names, their spelling, their checks."""
import json
import math
import re
from enum import IntEnum
from enum import StrEnum
from typing import Any
from typing import Final
from typing import NoReturn

from cubing_algs.constants import ORIENTATION_FACE_MOVES

VERSION: Final = 2

# A frame over this size closes the connection
MAX_FRAME: Final = 16 * 1024 * 1024

DAEMON_SOURCE: Final = 'daemon'
ARENA_SOURCE: Final = 'arena'

# Kind of the sessions of an arena
MATCH_KIND: Final = 'match'

LINK_TOPIC: Final = 'cube.link'
FACELETS_TOPIC: Final = 'cube.facelets'
GYRO_TOPIC: Final = 'cube.gyro'
MOVE_TOPIC: Final = 'cube.move'
HISTORY_TOPIC: Final = 'cube.history'
ROTATION_TOPIC: Final = 'cube.rotation'
HOLD_TOPIC: Final = 'cube.hold'

INFO_TOPIC: Final = 'session.info'
RECORD_TOPIC: Final = 'session.record'
STATS_TOPIC: Final = 'session.stats'
SOLVE_TOPIC: Final = 'session.solve'
TRAIN_TOPIC: Final = 'session.train'
DRILL_TOPIC: Final = 'session.drill'

STOPPING_TOPIC: Final = 'daemon.stopping'
RELOADED_TOPIC: Final = 'daemon.reloaded'

# The arena asks for the time of a client, which tells it
CLOCK_TOPIC: Final = 'arena.clock'
TELL_TOPIC: Final = 'clock.tell'

# What a source sends, passed on to the observers as it is
CUBE_TOPICS: Final = frozenset({
    LINK_TOPIC,
    'cube.hardware',
    'cube.battery',
    'cube.config',
    FACELETS_TOPIC,
    MOVE_TOPIC,
    HISTORY_TOPIC,
    ROTATION_TOPIC,
    HOLD_TOPIC,
    GYRO_TOPIC,
    'cube.solved',
    'cube.reset',
})

# Topics carrying a state, whose last event makes the snapshot
STICKY_TOPICS: Final = frozenset({
    LINK_TOPIC,
    'cube.hardware',
    'cube.battery',
    'cube.config',
    FACELETS_TOPIC,
    HOLD_TOPIC,
    INFO_TOPIC,
    'session.state',
    'session.scramble',
    'session.progress',
    'session.result',
    STATS_TOPIC,
})

# Topics of which only the last value matters to a late reader
MERGED_TOPICS: Final = frozenset({GYRO_TOPIC, FACELETS_TOPIC})

FACE_MOVE_RE: Final = re.compile(r"[URFDLB](?:2'?|')?")
CUBE_ROTATION_RE: Final = re.compile(r"[xyz](?:2'?|')?")

# The 24 ways to hold a cube, by the faces above and in front
CUBE_HOLDS: Final = frozenset(ORIENTATION_FACE_MOVES)


class CloseCode(IntEnum):
    """Reasons a server closes a connection."""

    BAD_HELLO = 4400
    REFUSED = 4401
    REMOVED = 4403
    TOO_SLOW = 4408
    REPLACED = 4409
    STOPPING = 4410
    BAD_VERSION = 4426


class Kind(StrEnum):
    """Kinds of session a daemon opens."""

    SOLVE = 'solve'
    DAILY = 'daily'
    GHOST = 'ghost'
    TRAIN = 'train'
    DRILL = 'drill'


class ErrorCode(StrEnum):
    """Errors of a server, the ones of the engine included."""

    BAD_REQUEST = 'bad_request'
    UNKNOWN_COMMAND = 'unknown_command'
    WRONG_STATE = 'wrong_state'
    NOT_ALLOWED = 'not_allowed'
    NOT_PILOT = 'not_pilot'
    NOT_SOURCE = 'not_source'
    NOT_HOST = 'not_host'
    PILOT_TAKEN = 'pilot_taken'
    SOURCE_TAKEN = 'source_taken'
    UNKNOWN_SESSION = 'unknown_session'
    NOT_FOUND = 'not_found'
    CONFLICT = 'conflict'
    TOO_LARGE = 'too_large'
    BUSY = 'busy'
    INVALID_CONFIG = 'invalid_config'
    STORAGE_FAILED = 'storage_failed'
    INTERNAL = 'internal'


class ProtocolError(Exception):
    """
    Something refused, on one side or the other.

    Attributes:
        code: Error code of the protocol.
        state: State of the attempt, when it is the reason.

    """

    def __init__(self, code: str, message: str, state: str = '') -> None:
        """
        Build the refusal.

        Args:
            code: Error code of the protocol.
            message: What is wrong, in English, for a log.
            state: State of the attempt, when it is the reason.

        """
        super().__init__(message)

        self.code = code
        self.state = state

    @property
    def as_error(self) -> dict[str, str]:
        """Spell the refusal the way a response carries it."""
        error = {'code': str(self.code), 'message': str(self)}
        if self.state:
            error['state'] = str(self.state)

        return error


class BadRequestError(ProtocolError):
    """A frame, or one of its fields, that means nothing."""

    def __init__(self, message: str) -> None:
        """
        Build the refusal.

        Args:
            message: What is wrong, in English, for a log.

        """
        super().__init__(ErrorCode.BAD_REQUEST, message)


def refuse_constant(name: str) -> NoReturn:
    """
    Refuse the numbers JSON does not have, and Python reads.

    Args:
        name: ``NaN``, ``Infinity`` or ``-Infinity``.

    Raises:
        ValueError: Always.

    """
    msg = f'{ name } is not JSON'
    raise ValueError(msg)


def encode(frame: dict[str, Any]) -> str:
    """
    Spell a frame.

    Args:
        frame: What to send.

    Returns:
        The text of the frame, in ASCII and without useless spaces: half
        a character sent by a client is escaped to the others, where it
        could not be written in UTF-8.

    """
    return json.dumps(frame, separators=(',', ':'))


def decode(text: str | bytes) -> dict[str, Any]:
    """
    Read a frame.

    Args:
        text: What was received.

    Returns:
        The object the frame carries.

    Raises:
        BadRequestError: It is no JSON object in a text frame.

    """
    if isinstance(text, bytes):
        msg = 'A frame is text'
        raise BadRequestError(msg)

    try:
        frame = json.loads(text, parse_constant=refuse_constant)
    except (ValueError, RecursionError) as error:
        msg = f'A frame is JSON: { error }'
        raise BadRequestError(msg) from error

    if not isinstance(frame, dict):
        msg = 'A frame is an object'
        raise BadRequestError(msg)

    return frame


class Fields:
    """
    Fields of an object received, read one by one.

    Nothing a client sends is trusted: a missing field, or one of
    another type, is a ``bad_request`` naming it.
    """

    def __init__(self, data: object, name: str = 'args') -> None:
        """
        Read an object.

        Args:
            data: What was received in its place, None for nothing.
            name: Name of the object, for the messages.

        Raises:
            BadRequestError: It is no object.

        """
        if data is None:
            data = {}
        if not isinstance(data, dict):
            msg = f'{ name } is an object'
            raise BadRequestError(msg)

        self.data: dict[str, Any] = data

    def text(self, name: str, default: str | None = None) -> str:
        """
        Read a text.

        Args:
            name: Name of the field.
            default: Value when missing, None to require it.

        Returns:
            The text.

        Raises:
            BadRequestError: It is missing, or something else.

        """
        value = self.data.get(name, default)
        if not isinstance(value, str):
            msg = f'{ name } is a text'
            raise BadRequestError(msg)

        return value

    def flag(self, name: str, *, default: bool = False) -> bool:
        """
        Read a boolean.

        Args:
            name: Name of the field.
            default: Value when missing.

        Returns:
            The boolean.

        Raises:
            BadRequestError: It is something else.

        """
        value = self.data.get(name, default)
        if not isinstance(value, bool):
            msg = f'{ name } is a boolean'
            raise BadRequestError(msg)

        return value

    def integer(
            self,
            name: str,
            default: int | None = None,
            minimum: int | None = None,
            maximum: int | None = None,
    ) -> int:
        """
        Read an integer.

        Args:
            name: Name of the field.
            default: Value when missing, None to require it.
            minimum: Smallest value taken.
            maximum: Largest value taken.

        Returns:
            The integer.

        Raises:
            BadRequestError: It is missing, out of bounds, or something
                else.

        """
        value = self.data.get(name, default)
        # A number written by JavaScript has no type of its own
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int):
            msg = f'{ name } is an integer'
            raise BadRequestError(msg)
        if (
                (minimum is not None and value < minimum)
                or (maximum is not None and value > maximum)
        ):
            msg = f'{ name } is out of bounds'
            raise BadRequestError(msg)

        return value

    def number(self, name: str, default: float) -> float:
        """
        Read a positive number, whole or not.

        Args:
            name: Name of the field.
            default: Value when missing.

        Returns:
            The number.

        Raises:
            BadRequestError: It is negative, or something else.

        """
        value: object = self.data.get(name, default)
        if (
                isinstance(value, bool)
                or not isinstance(value, int | float)
                # JSON spells the infinity 1e999
                or not 0 <= value < math.inf
        ):
            msg = f'{ name } is a positive number'
            raise BadRequestError(msg)

        return value

    def texts(self, name: str) -> list[str]:
        """
        Read a list of texts.

        Args:
            name: Name of the field.

        Returns:
            The texts, none when missing.

        Raises:
            BadRequestError: It is something else.

        """
        value = self.data.get(name, [])
        if not isinstance(value, list) or not all(
                isinstance(item, str) for item in value
        ):
            msg = f'{ name } is a list of texts'
            raise BadRequestError(msg)

        return value

    def matching(self, name: str, pattern: re.Pattern[str]) -> str:
        """
        Read a text of a given spelling.

        Args:
            name: Name of the field.
            pattern: What the whole text must match.

        Returns:
            The text.

        Raises:
            BadRequestError: It is missing, or spelled otherwise.

        """
        value = self.text(name)
        if not pattern.fullmatch(value):
            msg = f'{ name } is misspelled: { value[:20]!r }'
            raise BadRequestError(msg)

        return value
