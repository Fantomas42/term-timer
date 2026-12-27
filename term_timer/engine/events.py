"""Vocabulary of the engine: states, events, demands and refusals."""
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any
from typing import ClassVar
from typing import Final
from typing import NamedTuple

from term_timer.constants import MS_TO_NS_FACTOR

if TYPE_CHECKING:
    from term_timer.constants import SolveFlag
    from term_timer.solve import SolveData

STATE_TOPIC: Final = 'session.state'
SCRAMBLE_TOPIC: Final = 'session.scramble'
PROGRESS_TOPIC: Final = 'session.progress'
STEP_TOPIC: Final = 'session.step'
RESULT_TOPIC: Final = 'session.result'
CANCEL_TOPIC: Final = 'session.cancel'
END_TOPIC: Final = 'session.end'

# Written in the solves, whatever client saw the moves
TIMER_NAME: Final = 'Term-Timer'


class State(StrEnum):
    """States of an attempt, the names of version 1."""

    CONFIGURE = 'configure'
    INIT = 'init'
    SCRAMBLING = 'scrambling'
    SCRAMBLED = 'scrambled'
    INSPECTING = 'inspecting'
    INSPECTED = 'inspected'
    SOLVING = 'solving'
    STOP = 'stop'
    SAVING = 'saving'


class Verdict(StrEnum):
    """Decisions a pending attempt may be given."""

    SAVE = 'save'
    DNF = 'dnf'
    PLUS_TWO = 'plus_two'
    DISCARD = 'discard'
    RETRY = 'retry'


class Cancel(StrEnum):
    """Reasons an attempt ends without a result."""

    DISCARDED = 'discarded'
    RETRIED = 'retried'
    SKIPPED = 'skipped'
    MISFIRE = 'misfire'
    BAD_MOVE = 'bad_move'
    SOURCE_LOST = 'source_lost'
    PILOT_LOST = 'pilot_lost'
    CLOSED = 'closed'
    DELETED = 'deleted'


class End(StrEnum):
    """Reasons a session ends."""

    CLOSED = 'closed'
    COMPLETED = 'completed'
    ABANDONED = 'abandoned'
    STOPPED = 'stopped'


class Reason(StrEnum):
    """What makes a recorded attempt impossible, or doubtful."""

    SERIAL_GAP = 'serial_gap'
    CLOCK_BACKWARDS = 'clock_backwards'
    LATE_BATCH = 'late_batch'

    CLOCK_DRIFT = 'clock_drift'
    ARRIVAL_DRIFT = 'arrival_drift'
    REGULAR_CADENCE = 'regular_cadence'
    TPS_OUT_OF_RANGE = 'tps_out_of_range'
    SOLVER_LIKE = 'solver_like'


# The others are only doubts, for someone to decide of
IMPOSSIBLE: Final = frozenset({
    Reason.SERIAL_GAP, Reason.CLOCK_BACKWARDS, Reason.LATE_BATCH,
})


class Event(NamedTuple):
    """Something the engine decided, to be told to the clients."""

    topic: str
    data: dict[str, Any]


class RecordedMove(NamedTuple):
    """A move or a rotation of the solve, on the clock of the source."""

    move: str
    clock: int


class EngineError(Exception):
    """
    A refusal of the engine, nothing having changed.

    Attributes:
        code: Error code of the protocol.
        state: State the attempt is in, when it is the reason.

    """

    code: ClassVar[str] = 'internal'
    state: str = ''


class BadInputError(EngineError):
    """An input that means nothing."""

    code = 'bad_request'


class NotAllowedError(EngineError):
    """An input this session never takes."""

    code = 'not_allowed'


class NotFoundError(EngineError):
    """An input about someone, or something, that is not there."""

    code = 'not_found'


class NotHostError(EngineError):
    """An input only the host of a room may give."""

    code = 'not_host'


class SourceTakenError(EngineError):
    """A second source, where there is one already."""

    code = 'source_taken'


class WrongStateError(EngineError):
    """An input the current state does not take."""

    code = 'wrong_state'

    def __init__(self, message: str, state: str) -> None:
        """
        Build the refusal.

        Args:
            message: What is missing.
            state: State the attempt is in.

        """
        super().__init__(message)

        self.state = state


@dataclass(frozen=True)
class Result:
    """
    What an attempt that reached its stop is worth.

    Attributes:
        counter: Rank of the attempt in the session.
        time: Duration in nanoseconds, penalty excluded.
        flag: Flag of the solve, empty when it carries none.
        scramble: The scramble solved.
        moves: Moves and rotations recorded, empty on the keyboard.
        device: Name of the cube, empty on the keyboard.
        reasons: Checks the recorded moves failed.

    """

    counter: int
    time: int
    flag: 'SolveFlag'
    scramble: str
    moves: tuple[RecordedMove, ...] = ()
    device: str = ''
    reasons: tuple[Reason, ...] = ()

    @property
    def timed_moves(self) -> str:
        """Spell the moves the way a solve stores them."""
        if not self.moves:
            return ''

        first = self.moves[0].clock

        return ' '.join(
            f'{ move }@{ (clock - first) // MS_TO_NS_FACTOR }'
            for move, clock in self.moves
        )

    def as_save(self, date: int) -> 'SolveData':
        """
        Spell the attempt the way a session file stores it.

        Args:
            date: Epoch second of the attempt, given by the host since
                the engine has no clock.

        Returns:
            The solve, empty fields left out.

        """
        data: SolveData = {
            'date': date,
            'time': self.time,
            'scramble': self.scramble,
        }
        if self.flag:
            data['flag'] = self.flag
        data['timer'] = TIMER_NAME
        if self.device:
            data['device'] = self.device
        if self.moves:
            data['moves'] = self.timed_moves

        return data


@dataclass(frozen=True)
class Draw:
    """The next attempt needs a scramble, answered by ``prepare``."""


@dataclass(frozen=True)
class Keep:
    """An attempt just stopped, answered by ``kept`` once written."""

    result: Result


@dataclass(frozen=True)
class Settle:
    """
    A decision was taken, answered by ``settled`` or ``unsettled``.

    Attributes:
        result: The attempt decided of, already carrying its new flag.
        verdict: The decision.
        ending: Reason the session ends on, empty when it goes on.
        rating: Rating given to the attempt, 0 without one.

    """

    result: Result
    verdict: Verdict
    ending: str = ''
    rating: int = 0

    @property
    def withdrawn(self) -> bool:
        """Tell whether the attempt is taken back."""
        return self.verdict in {Verdict.DISCARD, Verdict.RETRY}


Demand = Draw | Keep | Settle
