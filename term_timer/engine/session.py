"""The state machine of a solving session, attempt after attempt."""
from dataclasses import dataclass
from dataclasses import replace
from typing import TYPE_CHECKING
from typing import Any
from typing import Final
from typing import NamedTuple

from cubing_algs.algorithm import Algorithm
from cubing_algs.constants import DEFAULT_CUBE_SIZE
from cubing_algs.constants import ORIENTATION_FACE_MOVES
from cubing_algs.exceptions import CubingAlgsError
from cubing_algs.move import Move
from cubing_algs.parsing import parse_moves
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.solver import facelets_to_facelets_algorithm
from cubing_algs.transform.invert import invert_moves
from cubing_algs.transform.translate import translate_moves
from cubing_algs.vcube import VCube

from term_timer.constants import DNF
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.constants import PLUS_TWO
from term_timer.engine.checks import MoveChecks
from term_timer.engine.cube import FollowedCube
from term_timer.engine.events import CANCEL_TOPIC
from term_timer.engine.events import END_TOPIC
from term_timer.engine.events import PROGRESS_TOPIC
from term_timer.engine.events import RESULT_TOPIC
from term_timer.engine.events import SCRAMBLE_TOPIC
from term_timer.engine.events import STATE_TOPIC
from term_timer.engine.events import STEP_TOPIC
from term_timer.engine.events import BadInputError
from term_timer.engine.events import Cancel
from term_timer.engine.events import Demand
from term_timer.engine.events import Draw
from term_timer.engine.events import End
from term_timer.engine.events import Event
from term_timer.engine.events import Keep
from term_timer.engine.events import NotAllowedError
from term_timer.engine.events import RecordedMove
from term_timer.engine.events import Result
from term_timer.engine.events import Settle
from term_timer.engine.events import SourceTakenError
from term_timer.engine.events import State
from term_timer.engine.events import Verdict
from term_timer.engine.events import WrongStateError
from term_timer.engine.gesture import GestureReader
from term_timer.engine.progress import ScrambleProgress
from term_timer.engine.recording import is_rotation
from term_timer.engine.recording import place
from term_timer.engine.steps import GhostSplits
from term_timer.engine.steps import StepTracker
from term_timer.transform import find_turn
from term_timer.transform import turn_hold

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation

    from term_timer.constants import SolveFlag
    from term_timer.solve import SolveData

FLAGS: Final[dict[Verdict, 'SolveFlag']] = {
    Verdict.DNF: DNF,
    Verdict.PLUS_TWO: PLUS_TWO,
}

READY_STATES: Final = frozenset({State.SCRAMBLED, State.INSPECTING})

UNSTARTED_STATES: Final = READY_STATES | {State.SCRAMBLING}

# Holds remembered: a move may be told after a rotation that followed it
HOLDS_KEPT: Final = 16


class Held(NamedTuple):
    """
    How the cube is held since a date, its faces above and in front.

    The rotation leading there is the one the source told, empty when it
    told the hold itself.
    """

    clock: int
    hold: str
    rotation: str = ''


@dataclass(frozen=True)
class SessionOptions:
    """
    What changes the rules of a session.

    Attributes:
        cube_size: Size of the cube.
        free_play: Whether the attempts are never decided of.
        solves: Attempts before the session ends, 0 for no limit.
        countdown: Length of the inspection in seconds, 0 for none.
        method: Method whose steps are watched.
        orientation: How the solver holds the cube, two faces.
        show_steps: Whether the steps are watched at all.
        retry: Whether a retry differs from a discard, an imposed
            scramble coming back anyway.
        total: Scrambles of the list the session goes through, 0
            without one.

    """

    cube_size: int = DEFAULT_CUBE_SIZE
    free_play: bool = False
    solves: int = 0
    countdown: float = 0
    method: str = 'cf4op'
    orientation: 'CubeOrientation' = 'UF'
    show_steps: bool = True
    retry: bool = True
    total: int = 0


class Attempt:
    """What is known of the attempt under way."""

    def __init__(self, scramble: Algorithm, *, cubed: bool) -> None:
        """
        Prepare an attempt, nothing having happened yet.

        Args:
            scramble: The scramble to solve.
            cubed: Whether a cube tells the moves, a key otherwise.

        """
        self.scramble = scramble
        self.cubed = cubed
        self.facelets = ''
        self.progress: ScrambleProgress | None = None
        self.starter = ''
        self.start_clock: int | None = None
        self.moves: list[RecordedMove] = []
        self.turned = False
        self.checks = MoveChecks()
        self.steps: StepTracker | None = None
        self.gestures: GestureReader | None = None
        self.result: Result | None = None


class SessionEngine:  # ruff: ignore[too-many-public-methods]
    """
    Rules of a solving session, on the cube or on the keyboard.

    Every input returns the events it caused, in the order they happen.
    When the engine needs what it may not do itself, it stops halfway
    with a ``demand``: the host answers it, with ``prepare``, ``kept``,
    ``settled`` or ``unsettled``, before giving any other input.

    A refused input raises ``EngineError`` and changes nothing.
    """

    def __init__(self, options: SessionOptions, counter: int = 1) -> None:
        """
        Build a session, not opened yet.

        Args:
            options: What changes the rules.
            counter: Rank of the first attempt.

        """
        self.options = options
        self.counter = counter
        self.state = State.CONFIGURE
        self.previous = ''
        self.ended = ''
        self.demand: Demand | None = None

        self.orientation_moves = parse_moves(
            ORIENTATION_FACE_MOVES[options.orientation],
        )
        self.reorient = translate_moves(self.orientation_moves)
        self.unorient = translate_moves(
            self.orientation_moves.transform(invert_moves),
        )

        self.source = ''
        self.device = ''
        self.cube: FollowedCube | None = None
        self.holds: list[Held] = []
        # A lost source is waited for, a detached one is not
        self.waiting = False

        self.attempt: Attempt | None = None
        # Scramble coming back, kept through a retry or a lost source
        self.pending: Algorithm | None = None
        self.attempts = 0
        # Times of the ghost to beat, on the scramble under way
        self.splits: GhostSplits = ()

    # Inputs of the host: the life of the session and of its source

    def open(self) -> list[Event]:
        """
        Open the session, and ask for its first scramble.

        Returns:
            The events of the opening.

        """
        self.require_no_demand()

        return [self.enter(State.CONFIGURE), *self.next_attempt()]

    def attach(
            self,
            client: str,
            facelets: str,
            device: str = '',
    ) -> list[Event]:
        """
        Take a cube as the source of the moves.

        An attempt whose scramble is not applied yet goes on with it.
        Further on, the cube waits for the next one.

        Args:
            client: Identifier of the client holding the cube.
            facelets: State the cube is in.
            device: Name of the cube.

        Returns:
            The events of the attempt it changed, if any.

        Raises:
            NotAllowedError: The session is not one of a 3x3x3.
            SourceTakenError: There is a source already.
            BadInputError: No cube can be in that state.

        """
        self.require_no_demand()

        if self.options.cube_size != DEFAULT_CUBE_SIZE:
            msg = 'Only a 3x3x3 session takes a cube'
            raise NotAllowedError(msg)
        if self.cube is not None:
            msg = 'The session has a source already'
            raise SourceTakenError(msg)

        if not facelets:
            msg = 'The state of the cube is missing'
            raise BadInputError(msg)

        try:
            cube = FollowedCube(facelets)
            if not cube.is_solved:
                # A twisted corner makes a valid drawing no scramble can
                # be reached from: better now than at the next attempt
                facelets_to_facelets_algorithm(
                    facelets, SOLVED_FACELETS_3x3x3,
                )
        except CubingAlgsError as error:
            raise BadInputError(str(error)) from error

        self.cube = cube
        self.source = client
        self.device = device
        self.waiting = False

        if self.state is State.INIT:
            return self.begin()
        if self.state is State.SCRAMBLING:
            return self.present(self.current.scramble)

        return []

    def detach(self) -> list[Event]:
        """
        Go on by hand, by decision.

        Returns:
            The events of the attempt it changed, if any.

        Raises:
            WrongStateError: There is no source, nor any waited for.

        """
        self.require_no_demand()

        if self.cube is None and not self.waiting:
            msg = 'No source to detach'
            raise WrongStateError(msg, self.state)

        self.release_cube()
        self.waiting = False

        if self.state is State.INIT:
            return self.begin()
        if self.state is State.SOLVING and self.current.cubed:
            return self.cancel(Cancel.SOURCE_LOST)
        if self.state is State.SCRAMBLING and self.current.cubed:
            return self.present(self.current.scramble)
        if self.state in READY_STATES:
            self.current.cubed = False

        return []

    def lose_source(self) -> list[Event]:
        """
        Go back to waiting for the source, which left without a word.

        Returns:
            The events of the attempt it changed, if any.

        """
        self.require_no_demand()

        if self.cube is None:
            return []

        self.release_cube()
        self.waiting = True

        if self.attempt is None or not self.attempt.cubed:
            return []
        if self.state is State.SOLVING:
            return self.cancel(Cancel.SOURCE_LOST)
        if self.state in UNSTARTED_STATES:
            self.pending = self.attempt.scramble
            return self.next_attempt()

        return []

    def close(self, reason: End = End.CLOSED) -> list[Event]:
        """
        End the session, a pending attempt being kept.

        Args:
            reason: What ends it.

        Returns:
            The events of the end.

        """
        self.require_no_demand()

        if self.state is State.SAVING:
            self.demand = Settle(self.result, Verdict.SAVE, reason)
            return []

        events = []
        if self.state is State.SOLVING:
            events.append(self.cancelled(Cancel.CLOSED))

        return [*events, self.end(reason)]

    # Inputs of the source

    def move(
            self,
            move: str,
            clock: int,
            *,
            serial: int | None = None,
            arrival: int | None = None,
            history: bool = False,
    ) -> list[Event]:
        """
        Follow a move of the cube.

        Args:
            move: The move, as the cube reports it.
            clock: Date of the move, on the clock of the source.
            serial: Counter of the cube, None when it did not say.
            arrival: Date the host received it at, only ever checked.
            history: Whether the cube tells it after the fact.

        Returns:
            What the move changed.

        """
        self.require_no_demand()

        if self.cube is None:
            return []

        self.cube.follow(move)

        if self.attempt is None or not self.attempt.cubed:
            return []

        if self.state is State.SCRAMBLING:
            return self.follow_scramble(move, clock)
        if self.state in READY_STATES:
            events = self.run(clock)
            self.record_move(move, clock, serial, arrival, history=history)
            return [*events, *self.watch_steps(clock)]
        if self.state is State.SOLVING:
            self.record_move(move, clock, serial, arrival, history=history)
            events = self.watch_steps(clock)
            if self.at_goal:
                events.append(self.finish(clock))
            return events
        if self.state is State.SAVING:
            self.read_gesture(move, clock)

        return []

    def rotation(self, move: str, clock: int) -> list[Event]:
        """
        Follow a rotation of the whole cube.

        It is part of what is read, a scramble, a solve or a gesture,
        and decides of nothing: neither a start, nor a stop. Before the
        first move, it only changes the way the cube is held.

        Args:
            move: The rotation, found by the source.
            clock: Date of the rotation, on the clock of the source.

        Returns:
            What the rotation changed.

        """
        self.require_no_demand()

        if self.cube is None:
            return []

        self.turn(move, clock)

        if self.attempt is None or not self.attempt.cubed:
            return []

        if self.state is State.SCRAMBLING:
            return self.follow_scramble(move, clock)
        if self.state is State.SOLVING:
            if self.attempt.turned:
                place(self.attempt.moves, RecordedMove(move, clock))
        elif self.state is State.SAVING:
            self.read_gesture(move, clock)

        return []

    def take_hold(self, orientation: str, clock: int) -> list[Event]:
        """
        Learn how the cube is held, the source having found it.

        Args:
            orientation: Its faces above and in front.
            clock: Since when, on the clock of the source.

        Returns:
            Nothing: it is only used by what follows.

        """
        self.require_no_demand()

        # The first one is remembered all the same: it tells that there is
        # a gyroscope
        if self.cube is not None and (
                not self.holds or orientation != self.held
        ):
            self.remember(Held(clock, orientation))

        return []

    # Inputs of the pilot

    def scrambled(self, clock: int) -> list[Event]:
        """
        Take the word of the solver that the cube is scrambled.

        Args:
            clock: Date of the key, on the clock of the pilot.

        Returns:
            The events of the attempt being ready.

        Raises:
            NotAllowedError: The cube says it by itself.

        """
        self.require_no_demand()
        self.require(State.SCRAMBLING, 'No scramble is being applied')

        if self.current.cubed:
            msg = 'The cube tells when it is scrambled'
            raise NotAllowedError(msg)

        return self.ready(clock)

    def skip(self) -> list[Event]:
        """
        Give a scramble up for another one.

        Returns:
            The events up to the next attempt.

        """
        self.require_no_demand()
        self.require(State.SCRAMBLING, 'No scramble to skip')

        return self.cancel(Cancel.SKIPPED)

    def start(self, client: str, clock: int) -> list[Event]:
        """
        Start the solve on a key, or at the end of the inspection.

        On a cube held by another client, the key and the moves are
        dated by two clocks: the first move will be the start.

        Args:
            client: Identifier of the client whose clock it is.
            clock: Date of the start.

        Returns:
            The events of the start.

        Raises:
            WrongStateError: Nothing is ready to start.

        """
        self.require_no_demand()

        if self.state not in READY_STATES:
            msg = 'No attempt to start'
            raise WrongStateError(msg, self.state)

        dated = not self.current.cubed or client == self.source

        return self.run(clock, client, dated=dated)

    def stop(self, client: str, clock: int) -> list[Event]:
        """
        Stop the solve on a key.

        Args:
            client: Identifier of the client whose clock it is.
            clock: Date of the key.

        Returns:
            The events of the stop, or of the cancellation when nothing
            can be timed.

        """
        self.require_no_demand()
        self.require(State.SOLVING, 'No attempt to stop')

        attempt = self.current

        if attempt.cubed:
            if not attempt.turned:
                return self.cancel(Cancel.MISFIRE)
            if client != self.source:
                clock = attempt.moves[-1].clock
        elif client != attempt.starter:
            return self.cancel(Cancel.PILOT_LOST)

        return [self.finish(clock)]

    def settle(
            self, verdict: str, then: str = 'next', rating: int = 0,
    ) -> list[Event]:
        """
        Decide of the pending attempt, and of what follows.

        Args:
            verdict: The decision.
            then: ``next`` or ``close``.
            rating: Rating given to the attempt, 0 without one.

        Returns:
            Nothing yet: the decision is effective once written.

        Raises:
            BadInputError: The decision does not exist.
            NotAllowedError: The decision is not offered here.

        """
        self.require_no_demand()
        self.require(State.SAVING, 'No attempt to settle')

        if verdict not in set(Verdict) or then not in {'next', 'close'}:
            msg = f'Unknown decision { verdict!r }, then { then!r }'
            raise BadInputError(msg)
        if verdict not in self.verdicts:
            msg = f'{ verdict } is not offered on this attempt'
            raise NotAllowedError(msg)
        if rating and (
                verdict != Verdict.SAVE or rating not in self.ratings
        ):
            msg = f'No rating { rating } on this decision'
            raise NotAllowedError(msg)

        self.demand_settlement(
            Verdict(verdict), closing=then == 'close', rating=rating,
        )

        return []

    # Answers of the host to a demand

    def prepare(
            self,
            scramble: Algorithm | None,
            splits: GhostSplits = (),
    ) -> list[Event]:
        """
        Answer ``Draw``.

        Args:
            scramble: The scramble drawn, None when there is no other.
            splits: Times of the ghost to beat on it, none without one.

        Returns:
            The events of the new attempt, or of the end of the session.

        """
        self.demand = None

        if scramble is None:
            return [self.end(End.COMPLETED)]

        self.splits = splits

        return self.present(scramble)

    def kept(
            self,
            extras: list[Event],
            *,
            saved: bool,
            solve: 'SolveData | None' = None,
            details: dict[str, Any] | None = None,
    ) -> list[Event]:
        """
        Answer ``Keep``.

        Args:
            extras: What the host has to say of the attempt, told after
                its result and before the decision.
            saved: Whether the attempt is written.
            solve: The attempt as it is stored, when the clients may
                see its moves.
            details: What else the host has to say in the result.

        Returns:
            The result, then the wait for a decision, or the next
            attempt when there is none to take.

        """
        self.demand = None

        result = self.result
        events = [
            Event(RESULT_TOPIC, {
                'counter': result.counter,
                'time': result.time,
                'flag': result.flag,
                'saved': saved,
                **({} if solve is None else {'solve': solve}),
                **(details or {}),
            }),
            *extras,
        ]

        if not self.deciding:
            self.counter += 1
            self.attempts += 1
            return [*events, *self.next_attempt()]

        held = ' '.join(f'{ turn }@0' for turn in self.find_lead())
        self.current.gestures = GestureReader(
            self.reorient, parse_moves(held) if held else None, self.held,
        )

        return [*events, self.enter(State.SAVING)]

    def settled(self, extras: list[Event]) -> list[Event]:
        """
        Answer ``Settle`` once the decision is written.

        Args:
            extras: What the host has to say of the settled attempt.

        Returns:
            The end of the attempt, and what follows it.

        Raises:
            RuntimeError: No decision is being written.

        """
        settlement = self.demand
        if not isinstance(settlement, Settle):
            msg = 'No decision is being written'
            raise RuntimeError(msg)  # ruff: ignore[type-check-without-type-error]

        self.demand = None

        events: list[Event] = []

        if settlement.verdict is Verdict.RETRY:
            events.append(self.cancelled(Cancel.RETRIED))
            self.pending = self.current.scramble
        elif settlement.verdict is Verdict.DISCARD:
            events.append(self.cancelled(Cancel.DISCARDED))
            self.attempts += 1
        else:
            self.counter += 1
            self.attempts += 1

        events.extend(extras)

        if settlement.ending:
            return [*events, self.end(End(settlement.ending))]

        return [*events, *self.next_attempt()]

    def unsettled(self) -> None:
        """Answer ``Settle`` when nothing could be written."""
        self.demand = None

    # What the machine is made of

    @property
    def current(self) -> Attempt:
        """
        Attempt under way, in the states that have one.

        Raises:
            RuntimeError: There is none.

        """
        if self.attempt is None:
            msg = f'No attempt in state { self.state }'
            raise RuntimeError(msg)

        return self.attempt

    @property
    def result(self) -> Result:
        """
        Result of the attempt under way, once stopped.

        Raises:
            RuntimeError: There is none.

        """
        if self.current.result is None:
            msg = f'No result in state { self.state }'
            raise RuntimeError(msg)

        return self.current.result

    @property
    def at_goal(self) -> bool:
        """Tell whether the cube is where the attempt has to lead it."""
        return self.cube is not None and self.cube.is_solved

    @property
    def flag(self) -> 'SolveFlag':
        """Flag of an attempt stopping now."""
        return DNF if self.current.cubed and not self.at_goal else ''

    @property
    def deciding(self) -> bool:
        """Tell whether the attempt that stopped waits for a decision."""
        return not self.options.free_play

    @property
    def ratings(self) -> list[int]:
        """Ratings the pending attempt may be given."""
        return []

    @property
    def verdicts(self) -> list[str]:
        """Decisions the pending attempt takes."""
        verdicts = [Verdict.SAVE]
        if not self.current.cubed:
            # The state of the cube is the flag of the others
            verdicts.extend((Verdict.DNF, Verdict.PLUS_TWO))
        verdicts.append(Verdict.DISCARD)
        if self.options.retry:
            verdicts.append(Verdict.RETRY)

        return [str(verdict) for verdict in verdicts]

    @property
    def accepts(self) -> dict[str, list[str]]:
        """Commands the current state takes, with their verdicts."""
        commands: dict[str, list[str]] = {}

        if self.state is State.SCRAMBLING:
            if not self.current.cubed:
                commands['attempt.scrambled'] = []
            commands['attempt.skip'] = []
        elif self.state in READY_STATES:
            commands['attempt.start'] = []
        elif self.state is State.SOLVING:
            commands['attempt.stop'] = []
        elif self.state is State.SAVING:
            commands['attempt.settle'] = self.verdicts

        commands['session.close'] = []

        return commands

    def require(self, state: State, message: str) -> None:
        """
        Refuse an input out of the only state taking it.

        Args:
            state: The state expected.
            message: What is missing otherwise.

        Raises:
            WrongStateError: The attempt is in another state.

        """
        if self.state is not state:
            raise WrongStateError(message, self.state)

    def require_no_demand(self) -> None:
        """
        Refuse an input while a demand waits for its answer.

        Raises:
            RuntimeError: The host broke its part of the contract.

        """
        if self.demand is not None or self.ended:
            msg = f'No input is taken: { self.demand or self.ended }'
            raise RuntimeError(msg)

    def enter(self, state: State, at: int | None = None) -> Event:
        """
        Enter a state.

        Args:
            state: The state entered.
            at: Date of what caused it, None when nothing dated did.

        Returns:
            The event announcing it.

        """
        previous = self.previous
        self.previous = self.state = state

        data: dict[str, Any] = {
            'state': state,
            'previous': previous,
            'counter': self.counter,
            'accepts': self.accepts,
        }
        if at is not None:
            data['at'] = at
        if state is State.INSPECTING:
            data['countdown'] = self.options.countdown
        if state is State.SAVING and self.ratings:
            data['ratings'] = self.ratings

        return Event(STATE_TOPIC, data)

    def end(self, reason: End) -> Event:
        """
        End the session for good.

        Args:
            reason: What ends it.

        Returns:
            The event announcing it.

        """
        self.ended = reason

        return Event(END_TOPIC, {'reason': reason})

    def release_cube(self) -> None:
        """Forget the cube and the client holding it."""
        self.cube = None
        self.source = ''
        self.device = ''
        self.holds = []

    @property
    def held(self) -> str:
        """How the cube is held, in the usual way until told otherwise."""
        return self.holds[-1].hold if self.holds else self.options.orientation

    def remember(self, held: Held) -> None:
        """
        Remember a change of hold.

        Args:
            held: The new one.

        """
        self.holds = [*self.holds[1 - HOLDS_KEPT:], held]

    def turn(self, move: str, clock: int) -> None:
        """
        Remember the hold a rotation leads to.

        Args:
            move: The rotation, as the source tells it.
            clock: Its date.

        """
        turned = str(self.reorient(parse_moves(move)))
        self.remember(Held(clock, turn_hold(self.held, turned), move))

    def find_lead(self, clock: int | None = None) -> list[str]:
        """
        Find what leads from the usual hold to the one of the cube.

        Args:
            clock: The date to look at, None for now.

        Returns:
            The rotations, in the frame of the cube.

        """
        hold = self.held
        if clock is not None:
            hold = next(
                (
                    held.hold for held in reversed(self.holds)
                    if held.clock <= clock
                ),
                self.options.orientation,
            )
        turn = find_turn(self.options.orientation, hold)

        return str(self.unorient(parse_moves(turn))).split() if turn else []

    def find_overtaken(self, clock: int) -> list[Held]:
        """
        Find the rotations heard before a move, and done after it.

        Args:
            clock: The date of the move.

        Returns:
            What the cube went through since.

        """
        return [
            held for held in self.holds
            if held.rotation and held.clock > clock
        ]

    def next_attempt(self) -> list[Event]:
        """
        Go for another attempt, unless the session is complete.

        Returns:
            The events up to the next demand, or to the lasting state.

        """
        if self.options.solves and self.attempts >= self.options.solves:
            return [self.end(End.COMPLETED)]

        self.attempt = None
        events = [self.enter(State.INIT)]

        if self.waiting:
            return events

        return [*events, *self.begin()]

    def begin(self) -> list[Event]:
        """
        Prepare an attempt, on the scramble coming back or a new one.

        Returns:
            The events of the scramble, none while it is demanded.

        """
        pending, self.pending = self.pending, None

        if pending is not None:
            return self.present(pending)

        self.demand = Draw()

        return []

    def present(self, scramble: Algorithm) -> list[Event]:
        """
        Show a scramble, and wait for it to be applied.

        A cube that is not at its goal is led to the scrambled state from
        the one it is in. The scramble recorded stays the one drawn.

        Args:
            scramble: The scramble of the attempt.

        Returns:
            The events of the scramble, and of the attempt being ready
            when the cube is in that state already.

        """
        attempt = Attempt(scramble, cubed=self.cube is not None)
        self.attempt = attempt

        target = self.starting_cube()
        target.rotate(scramble)
        attempt.facelets = target.state

        path = scramble
        if self.cube is not None and not self.at_goal:
            path = facelets_to_facelets_algorithm(
                self.cube.facelets, target.state,
            )
        oriented = self.reorient(path)

        events = [
            Event(SCRAMBLE_TOPIC, {
                'scramble': str(scramble),
                'oriented': str(oriented),
                'rotation': str(self.orientation_moves),
                'facelets': target.state,
                'cube_size': self.options.cube_size,
                'index': self.counter,
                'total': self.options.total,
                **self.scramble_details(oriented),
            }),
            self.enter(State.SCRAMBLING),
        ]

        if self.cube is None:
            return events

        attempt.progress = ScrambleProgress(oriented, self.reorient)

        if self.cube.reached(target.state):
            events.append(Event(
                PROGRESS_TOPIC, attempt.progress.report(complete=True),
            ))
            events.extend(self.ready())

        return events

    def starting_cube(self) -> VCube:
        """
        Build the cube the scramble is applied on.

        Returns:
            A solved cube.

        """
        return VCube(size=self.options.cube_size)

    def scramble_details(self, oriented: Algorithm) -> dict[str, Any]:  # ruff: ignore[unused-method-parameter]
        """
        Tell what goes with a scramble.

        Args:
            oriented: The scramble to apply, as the solver sees it.

        Returns:
            The times to beat, when there are some.

        """
        return {'splits': self.splits} if self.splits else {}

    def follow_scramble(self, move: str, clock: int) -> list[Event]:
        """
        Follow the scramble being applied on the cube.

        Args:
            move: The move or the rotation.
            clock: Its date, on the clock of the source.

        Returns:
            The progress, and the attempt being ready when reached.

        """
        progress = self.current.progress
        if self.cube is None or progress is None:
            return []

        if not progress.follow(self.timed(move, clock)):
            return []

        complete = self.cube.reached(self.current.facelets)
        events = [Event(PROGRESS_TOPIC, progress.report(complete=complete))]

        if complete:
            events.extend(self.ready(clock))

        return events

    def ready(self, clock: int | None = None) -> list[Event]:
        """
        Wait for the start, through the inspection when there is one.

        Args:
            clock: Date of the scramble being over, None when it was
                over before being shown.

        Returns:
            The events of the attempt being ready.

        """
        events = [self.enter(State.SCRAMBLED, clock)]

        if self.options.countdown:
            events.append(self.enter(State.INSPECTING, clock))

        return events

    def run(
            self,
            clock: int,
            client: str = '',
            *,
            dated: bool = True,
    ) -> list[Event]:
        """
        Let the time run.

        Args:
            clock: Date of the start.
            client: Client starting it, empty for the cube itself.
            dated: Whether the date is on the clock the stop will use.

        Returns:
            The events of the start.

        """
        events = []
        if self.state is State.INSPECTING:
            events.append(self.enter(State.INSPECTED, clock))

        attempt = self.current
        attempt.starter = client
        attempt.start_clock = clock if dated else None

        if attempt.cubed and self.options.show_steps:
            attempt.steps = StepTracker(
                self.options.method, self.options.orientation,
                self.splits,
            )

        return [*events, self.enter(State.SOLVING, clock)]

    def record_move(
            self,
            move: str,
            clock: int,
            serial: int | None,
            arrival: int | None,
            *,
            history: bool = False,
    ) -> None:
        """
        Write a move of the solve down.

        Args:
            move: The move, as the cube reports it.
            clock: Its date, on the clock of the source.
            serial: Counter of the cube, None when it did not say.
            arrival: Date the host received it at.
            history: Whether the cube told it after the fact.

        """
        attempt = self.current
        if attempt.start_clock is None:
            attempt.start_clock = clock

        first, attempt.turned = not attempt.turned, True
        if first:
            attempt.moves.extend(
                RecordedMove(turn, clock) for turn in self.find_lead(clock)
            )
        place(attempt.moves, RecordedMove(move, clock))
        if first:
            for held in self.find_overtaken(clock):
                place(
                    attempt.moves, RecordedMove(held.rotation, held.clock),
                )
        if not is_rotation(move):
            attempt.checks.follow(clock, serial, arrival, history=history)

    def watch_steps(self, clock: int) -> list[Event]:
        """
        Look for the steps the last move completed.

        Args:
            clock: The date of that move.

        Returns:
            One event per step.

        """
        attempt = self.current
        if attempt.steps is None or self.cube is None:
            return []

        elapsed = clock - (attempt.start_clock or 0)

        return [
            Event(STEP_TOPIC, step)
            for step in attempt.steps.follow(
                self.cube.facelets, attempt.moves, elapsed,
            )
        ]

    def finish(self, clock: int) -> Event:
        """
        Stop the time, and ask for the attempt to be written.

        Args:
            clock: Date of the stop, on the clock of the start.

        Returns:
            The event of the stop.

        """
        attempt = self.current

        start = clock if attempt.start_clock is None else attempt.start_clock

        attempt.result = Result(
            counter=self.counter,
            # A clock going backwards is a check of its own, never a
            # negative time in a session file
            time=max(clock - start, 0),
            flag=self.flag,
            scramble=str(attempt.scramble),
            moves=tuple(attempt.moves),
            device=self.device if attempt.cubed else '',
            reasons=attempt.checks.reasons,
        )
        self.demand = Keep(attempt.result)

        return self.enter(State.STOP, clock)

    def cancelled(self, reason: Cancel) -> Event:
        """
        Announce an attempt without a result.

        Args:
            reason: Why it has none.

        Returns:
            The event of the cancellation.

        """
        return Event(
            CANCEL_TOPIC, {'counter': self.counter, 'reason': reason},
        )

    def cancel(self, reason: Cancel) -> list[Event]:
        """
        Drop the attempt under way for another one.

        An attempt nobody gave up, its source or its pilot being lost,
        is not one of those the session counts.

        Args:
            reason: Why it is dropped.

        Returns:
            The events up to the next attempt.

        """
        if reason not in {Cancel.SOURCE_LOST, Cancel.PILOT_LOST}:
            self.attempts += 1

        return [self.cancelled(reason), *self.next_attempt()]

    def read_gesture(self, move: str, clock: int) -> None:
        """
        Read a move made in front of the decision.

        Args:
            move: The move or the rotation.
            clock: Its date, on the clock of the source.

        """
        gestures = self.current.gestures
        if gestures is None:
            return

        decision = gestures.read(self.timed(move, clock))
        if is_rotation(move):
            decision = gestures.turn(self.held, clock) or decision
        if decision is not None:
            self.demand_settlement(
                decision.verdict, closing=decision.closing,
            )

    def demand_settlement(
            self, verdict: Verdict, *, closing: bool, rating: int = 0,
    ) -> None:
        """
        Ask for a decision to be written.

        Args:
            verdict: The decision.
            closing: Whether the session ends on it.
            rating: Rating given to the attempt, 0 without one.

        """
        flag = FLAGS.get(verdict)
        result = (
            self.result if flag is None
            else replace(self.result, flag=flag)
        )

        self.demand = Settle(
            result, verdict, End.CLOSED if closing else '', rating,
        )

    @staticmethod
    def timed(move: str, clock: int) -> Move:
        """
        Stamp a move with its date, the way algorithms carry it.

        Args:
            move: The move.
            clock: Its date in nanoseconds.

        Returns:
            The move, timed in milliseconds.

        """
        return Move(f'{ move }@{ clock // MS_TO_NS_FACTOR }')
