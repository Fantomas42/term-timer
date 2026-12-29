"""Rules of a match, seen from the cube of one of its players."""
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any
from typing import Final
from typing import override

from cubing_algs.algorithm import Algorithm

from term_timer.constants import DNF
from term_timer.engine.checks import GO_TOLERANCE
from term_timer.engine.checks import MatchMove
from term_timer.engine.checks import find_doubts
from term_timer.engine.events import IMPOSSIBLE
from term_timer.engine.events import End
from term_timer.engine.events import Event
from term_timer.engine.events import NotAllowedError
from term_timer.engine.events import Reason
from term_timer.engine.events import Result
from term_timer.engine.events import State
from term_timer.engine.events import WrongStateError
from term_timer.engine.recording import place
from term_timer.engine.session import READY_STATES
from term_timer.engine.session import SessionEngine
from term_timer.engine.session import SessionOptions

if TYPE_CHECKING:
    from term_timer.constants import SolveFlag


class Cause(StrEnum):
    """How the attempt of a player ended."""

    SOLVED = 'solved'
    STOPPED = 'stopped'
    NOT_SCRAMBLED = 'not_scrambled'
    TOO_LONG = 'too_long'
    LOST = 'lost'
    LEFT = 'left'


# The others have no time: nothing was turned, or nothing ended it
TIMED_CAUSES: Final = frozenset({Cause.SOLVED, Cause.STOPPED})


class Judgment(StrEnum):
    """What the checks make of a result."""

    VERIFIED = 'verified'
    SUSPECT = 'suspect'
    REFUSED = 'refused'


class Ruling(StrEnum):
    """What the host makes of a result the checks leave to them."""

    ACCEPT = 'accept'
    REFUSE = 'refuse'


@dataclass(frozen=True)
class Outcome:
    """
    What a match is worth for one of its players.

    Attributes:
        cause: How the attempt ended.
        time: Nanoseconds since the GO, 0 for a cause without a time.
        reasons: Checks the moves failed.
        at: The GO on the clock of the player, None without a start.
        facelets: State the cube started from, empty without a start.
        moves: Everything turned since the start.
        ruling: What the host made of it, None as long as they did not.

    """

    cause: Cause
    time: int = 0
    reasons: tuple[Reason, ...] = ()
    at: int | None = None
    facelets: str = ''
    moves: tuple[MatchMove, ...] = ()
    ruling: Ruling | None = None

    @property
    def flag(self) -> 'SolveFlag':
        """Flag of the attempt: only a solved cube has none."""
        return '' if self.cause is Cause.SOLVED else DNF

    @property
    def verdict(self) -> Judgment:
        """What the checks make of it."""
        if not self.reasons:
            return Judgment.VERIFIED
        if IMPOSSIBLE.isdisjoint(self.reasons):
            return Judgment.SUSPECT

        return Judgment.REFUSED

    @property
    def is_doubtful(self) -> bool:
        """Tell whether the host has something to decide of."""
        return bool(self.time) and (
            self.verdict is not Judgment.VERIFIED
            or self.cause is Cause.STOPPED
        )

    @property
    def worth(self) -> int:
        """Time it is ranked with, 0 for a DNF or a refused one."""
        if self.ruling is Ruling.ACCEPT:
            return self.time
        if (
                self.ruling is Ruling.REFUSE
                or self.flag or self.verdict is Judgment.REFUSED
        ):
            return 0

        return self.time

    @property
    def as_solve(self) -> dict[str, Any]:
        """The moves, the way the end of a match publishes them."""
        data: dict[str, Any] = {'facelets': self.facelets}
        if self.at is not None:
            data['at'] = self.at
            data['moves'] = [
                {
                    name: value for name, value in move._asdict().items()
                    if name != 'arrival'
                }
                for move in self.moves
            ]

        return data


class MatchEngine(SessionEngine):  # ruff: ignore[too-many-public-methods]
    """
    Rules of the session of a player, match after match.

    The room conducts it: it gives the scramble, starts the inspection
    once everyone is scrambled, and tells the GO. The engine says how the
    cube stands, and the ``outcome`` of the match once there is one.

    It demands nothing: a match has no decision, and nothing is written.
    """

    def __init__(self, options: SessionOptions) -> None:
        """
        Build a session, not opened yet.

        Args:
            options: What changes the rules.

        """
        super().__init__(options)

        self.outcome: Outcome | None = None

        # Whether a bot plays, announced as one: it has no hand
        self.is_bot = False

        # The GO, on the clock of the player and on the one of the arena
        self.at = 0
        self.go_date = 0
        # What the inspection under way lasts, in seconds
        self.seconds = 0.0

        self.start_facelets = ''
        self.trace: list[MatchMove] = []

    @property
    def is_scrambled(self) -> bool:
        """Tell whether the cube waits for the others, or for the GO."""
        return self.state in READY_STATES

    # Inputs of the room

    def play(self, scramble: Algorithm, number: int) -> list[Event]:
        """
        Go for a match, as soon as there is a cube for it.

        Args:
            scramble: The scramble of the match.
            number: Its rank in the battle, from 1.

        Returns:
            The events of the scramble, none while a cube is missing.

        """
        self.require_no_demand()

        self.outcome = None
        self.counter = number
        self.pending = scramble

        return self.begin()

    def inspect(
            self, at: int, go_date: int, seconds: float,
    ) -> list[Event]:
        """
        Start the inspection, or go on with it.

        Args:
            at: Date of the GO, on the clock of the player.
            go_date: The same on the clock of the arena.
            seconds: What the inspection still lasts.

        Returns:
            The event of the inspection.

        """
        self.require_no_demand()
        self.require(State.SCRAMBLED, 'The cube is not scrambled')

        self.at = at
        self.go_date = go_date
        self.seconds = seconds

        return [self.enter(State.INSPECTING)]

    def hold(self) -> list[Event]:
        """
        Put the GO off, someone else not being scrambled any more.

        Returns:
            The event of the cube waiting again.

        """
        self.require_no_demand()
        self.require(State.INSPECTING, 'No inspection to put off')

        return [self.enter(State.SCRAMBLED)]

    def go(self) -> list[Event]:
        """
        Let the time run, from the date the GO was announced at.

        Returns:
            The events of the start.

        Raises:
            RuntimeError: There is no cube, which the state forbids.

        """
        self.require_no_demand()
        self.require(State.INSPECTING, 'No inspection to end')

        if self.cube is None:
            msg = 'An inspection without a cube'
            raise RuntimeError(msg)

        self.start_facelets = self.cube.facelets
        self.trace = []

        return self.run(self.at)

    def fail(self, cause: Cause) -> list[Event]:
        """
        End the match without a time.

        Args:
            cause: What the player did not do, or what became of them.

        Returns:
            The events of the end, none when there was nothing to see.

        """
        self.require_no_demand()

        self.pending = None

        if self.state is State.SOLVING:
            self.outcome = self.conclude(cause)
            self.current.result = Result(
                counter=self.counter,
                time=0,
                flag=DNF,
                scramble=str(self.current.scramble),
                moves=tuple(self.current.moves),
                device=self.device,
            )
            return [self.enter(State.STOP), *self.kept([], saved=False)]

        self.outcome = Outcome(cause)

        return [] if self.state is State.INIT else self.next_attempt()

    # Inputs of the player

    @override
    def move(
            self,
            move: str,
            clock: int,
            *,
            serial: int | None = None,
            arrival: int | None = None,
            cube_timestamp: int | None = None,
            history: bool = False,
    ) -> list[Event]:
        """
        Follow a move of the cube.

        Before the GO it is a false start, whose way back is shown. The
        GO being the start, the move following it is one like another.

        Args:
            move: The move, as the cube reports it.
            clock: Date of the move, on the clock of the player.
            serial: Counter of the cube, None when it did not say.
            arrival: Date the arena received it at.
            cube_timestamp: Its date on the clock of the cube.
            history: Whether the cube tells it after the fact.

        Returns:
            What the move changed.

        """
        self.require_no_demand()

        if self.cube is None:
            return []

        events: list[Event] = []

        if self.is_scrambled:
            if not self.is_past_go(clock, arrival):
                self.cube.follow(move)
                return self.present(self.current.scramble)
            events = self.go()

        if self.state is State.SOLVING:
            first = not self.trace
            if first:
                self.trace.extend(
                    MatchMove(turn, clock) for turn in self.find_lead(clock)
                )
            place(
                self.trace,
                MatchMove(
                    move, clock, cube_timestamp, serial, history, arrival,
                ),
            )
            for held in self.find_overtaken(clock) if first else ():
                place(self.trace, MatchMove(held.rotation, held.clock))

        events += super().move(
            move, clock, serial=serial, arrival=arrival, history=history,
        )

        if self.demand is not None:
            events += self.kept([], saved=False)

        return events

    def is_past_go(self, clock: int, arrival: int | None) -> bool:
        """
        Tell whether a move made during the inspection is a real start.

        The GO is dated ahead: its player may see it, turn, and be heard
        a hair before the arena believes it is time. Further ahead than
        that, the date is a wrong one.

        Args:
            clock: Date of the move, on the clock of the player.
            arrival: Date the arena received it at.

        Returns:
            True when the player had seen the GO.

        """
        return (
            self.state is State.INSPECTING
            and clock >= self.at
            and (arrival is None or arrival >= self.go_date - GO_TOLERANCE)
        )

    @override
    def rotation(self, move: str, clock: int) -> list[Event]:
        """
        Follow a rotation of the whole cube.

        Args:
            move: The rotation, found by the source.
            clock: Date of the rotation, on the clock of the player.

        Returns:
            What the rotation changed.

        """
        events = super().rotation(move, clock)

        if self.state is State.SOLVING and self.current.turned:
            place(self.trace, MatchMove(move, clock))

        return events

    @override
    def stop(self, client: str, clock: int) -> list[Event]:
        """
        Give the solve up, or end one whose last move was never heard.

        The time is the one of the last move: a key says nothing of when
        the cube was solved.

        Args:
            client: Identifier of the client whose clock it is.
            clock: Date of the key.

        Returns:
            The events of the stop.

        Raises:
            WrongStateError: Nothing was turned yet.

        """
        self.require_no_demand()
        self.require(State.SOLVING, 'No attempt to stop')

        last = self.current.checks.last_clock
        if last is None:
            msg = 'Nothing was turned yet'
            raise WrongStateError(msg, self.state)

        return [self.finish(last), *self.kept([], saved=False)]

    @override
    def detach(self) -> list[Event]:
        """
        Let the cube go: a match is never played by hand.

        Returns:
            The events of the attempt it changed, if any.

        Raises:
            WrongStateError: There is no source.

        """
        self.require_no_demand()

        if self.cube is None:
            msg = 'No source to detach'
            raise WrongStateError(msg, self.state)

        return self.lose_source()

    @override
    def lose_source(self) -> list[Event]:
        """
        Go back to waiting for the source, unless the time runs.

        Returns:
            The events of the attempt it changed, if any.

        """
        self.require_no_demand()

        events = (
            self.fail(Cause.LOST) if self.state is State.SOLVING else []
        )

        return [*events, *super().lose_source()]

    @override
    def close(self, reason: End = End.CLOSED) -> list[Event]:
        """
        End the session. The room already gave the match a result.

        Args:
            reason: What ends it.

        Returns:
            The event of the end.

        """
        self.require_no_demand()

        return [self.end(reason)]

    @override
    def scrambled(self, clock: int) -> list[Event]:
        """
        Refuse to take the word of a player.

        Args:
            clock: Date of the key.

        Raises:
            NotAllowedError: Always.

        """
        msg = 'The cube tells when it is scrambled'
        raise NotAllowedError(msg)

    @override
    def skip(self) -> list[Event]:
        """
        Refuse to give the scramble up.

        Raises:
            NotAllowedError: Always.

        """
        msg = 'Everyone has the same scramble in a match'
        raise NotAllowedError(msg)

    @override
    def start(self, client: str, clock: int) -> list[Event]:
        """
        Refuse to start alone.

        Args:
            client: Identifier of the client.
            clock: Date of the key.

        Raises:
            NotAllowedError: Always.

        """
        msg = 'The arena starts everyone at once'
        raise NotAllowedError(msg)

    @override
    def settle(
            self, verdict: str, then: str = 'next', rating: int = 0,
    ) -> list[Event]:
        """
        Refuse to decide of a result.

        Args:
            verdict: The decision.
            then: ``next`` or ``close``.
            rating: Rating given to the attempt.

        Raises:
            NotAllowedError: Always.

        """
        msg = 'A match has no decision'
        raise NotAllowedError(msg)

    # What the machine is made of

    @property
    @override
    def deciding(self) -> bool:
        """Tell that a match is never decided of by its player."""
        return False

    @property
    @override
    def accepts(self) -> dict[str, list[str]]:
        """Commands the current state takes."""
        return {'attempt.stop': []} if self.state is State.SOLVING else {}

    @override
    def begin(self) -> list[Event]:
        """
        Show the scramble of the match, once there is a cube for it.

        Returns:
            The events of the scramble, none without one nor a cube.

        """
        if self.pending is None or self.cube is None:
            return []

        return super().begin()

    @override
    def enter(self, state: State, at: int | None = None) -> Event:
        """
        Enter a state.

        Args:
            state: The state entered.
            at: Date of what caused it, None when nothing dated did.

        Returns:
            The event announcing it.

        """
        event = super().enter(state, at)
        if state is State.INSPECTING:
            event.data['countdown'] = self.seconds

        return event

    @override
    def ready(self, clock: int | None = None) -> list[Event]:
        """
        Wait for the others, the inspection being common.

        Args:
            clock: Date of the scramble being over, None when it was
                over before being shown.

        Returns:
            The event of the cube being scrambled.

        """
        return [self.enter(State.SCRAMBLED, clock)]

    @override
    def finish(self, clock: int) -> Event:
        """
        Stop the time.

        Args:
            clock: Date of the last move, on the clock of the player.

        Returns:
            The event of the stop.

        """
        event = super().finish(clock)

        self.outcome = self.conclude(
            Cause.SOLVED if self.at_goal else Cause.STOPPED,
            self.result.time,
            (
                *self.result.reasons,
                *find_doubts(
                    self.trace, self.at, self.go_date, self.start_facelets,
                    by_hand=self.at_goal and not self.is_bot,
                ),
            ),
        )

        return event

    def conclude(
            self,
            cause: Cause,
            time: int = 0,
            reasons: tuple[Reason, ...] = (),
    ) -> Outcome:
        """
        Sum up an attempt that started.

        Args:
            cause: How it ended.
            time: Its time, 0 when it has none.
            reasons: Checks its moves failed.

        Returns:
            What the match is worth.

        """
        return Outcome(
            cause, time, reasons,
            at=self.at,
            facelets=self.start_facelets,
            moves=tuple(self.trace),
        )
