"""Rules of a drill, one algorithm executed over and over."""
from typing import TYPE_CHECKING
from typing import Final
from typing import NamedTuple
from typing import override

from cubing_algs.algorithm import Algorithm
from cubing_algs.constants import ORIENTATION_FACE_MOVES
from cubing_algs.move import Move
from cubing_algs.parsing import parse_moves
from cubing_algs.transform.translate import translate_moves

from term_timer.constants import SECOND
from term_timer.engine.events import CANCEL_TOPIC
from term_timer.engine.events import Cancel
from term_timer.engine.events import End
from term_timer.engine.events import Event
from term_timer.engine.events import State
from term_timer.engine.recording import is_rotation
from term_timer.engine.session import READY_STATES
from term_timer.engine.session import Attempt
from term_timer.engine.session import SessionEngine
from term_timer.engine.session import SessionOptions

if TYPE_CHECKING:
    from term_timer.constants import SolveFlag


# States in which a move belongs to the rep
FOLLOWED_STATES: Final = READY_STATES | {State.SOLVING}

# Time left to a gyroscope to tell a rotation, once the next move is done:
# the longest one of the recorded session came 0.6 s late
ROTATION_DELAY: Final = 6 * SECOND // 10


class DrillMove(NamedTuple):
    """A move or a rotation, as the cube told it."""

    move: str
    clock: int
    serial: int | None = None
    arrival: int | None = None


class DrillProgress:
    """Moves of a rep, compared to its algorithm."""

    def __init__(self, algorithm: Algorithm) -> None:
        """
        Start with nothing executed.

        Args:
            algorithm: The moves expected, in the frame of the solver.

        """
        self.algorithm = algorithm
        self.done = 0
        # Quarter turns made of a half turn, and their direction
        self.turned = 0
        self.direction = 0

    @property
    def complete(self) -> bool:
        """Tell whether the algorithm is over."""
        return self.done == len(self.algorithm)

    @property
    def expected(self) -> Move:
        """Move to make next, or to finish."""
        return self.algorithm[self.done]

    def follow(self, move: Move) -> bool:
        """
        Take a move into account.

        A half turn is made in either direction, but not in both: its
        quarter turns would undo each other.

        Args:
            move: The move, in the frame of the solver.

        Returns:
            Whether it is the one expected.

        """
        expected = self.expected
        if move.base_move != expected.base_move:
            return False

        if expected.is_double:
            direction = 1 if move.quarter_turns > 0 else -1
            if self.direction not in {0, direction}:
                return False

            self.direction = direction
            self.turned += abs(move.quarter_turns)
            if self.turned < 2:
                return True

            self.turned = self.direction = 0
        elif move.quarter_turns != expected.quarter_turns:
            return False

        self.done += 1

        return True


class DrillEngine(SessionEngine):
    """
    Rules of a drill session.

    A rep is an attempt without a scramble nor a decision: it is ready
    as soon as the one before it is over. On a cube every move counts,
    a rotation as well, and a wrong one ends the session.
    """

    def __init__(
            self, options: SessionOptions, algorithm: Algorithm,
    ) -> None:
        """
        Build a session, not opened yet.

        Args:
            options: What changes the rules.
            algorithm: The algorithm, in the frame of the solver.

        """
        super().__init__(options)

        self.algorithm = algorithm
        self.progress = DrillProgress(algorithm)
        # Moves waiting for the rotation done before them
        self.queued: list[DrillMove] = []

    @property
    def deciding(self) -> bool:
        """Tell that a rep is never decided of."""
        return False

    @property
    def flag(self) -> 'SolveFlag':
        """Tell that a rep stopped by a key is one all the same."""
        return ''

    # What comes before the first move

    def begin(self) -> list[Event]:
        """
        Prepare a rep, whatever the state of the cube.

        Returns:
            The event of the rep being ready.

        """
        self.attempt = Attempt(Algorithm(), cubed=self.cube is not None)
        self.progress = DrillProgress(self.algorithm)

        # Moves of this rep, done while the last one waited for a rotation
        if self.cube is None:
            self.queued = []

        return [self.enter(State.SCRAMBLED), *self.catch_up()]

    def attach(
            self, client: str, facelets: str, device: str = '',
    ) -> list[Event]:
        """
        Take a cube as the source of the moves, a rep not started too.

        Args:
            client: Identifier of the client holding the cube.
            facelets: State the cube is in.
            device: Name of the cube.

        Returns:
            The event of the rep being ready on the cube, if it is.

        """
        waiting = self.state is State.SCRAMBLED
        events = super().attach(client, facelets, device)

        return self.begin() if waiting else events

    def detach(self) -> list[Event]:
        """
        Go on by hand, by decision, a rep not started too.

        Returns:
            The events of the rep it changed, if any.

        """
        waiting = self.state is State.SCRAMBLED
        events = super().detach()

        return self.begin() if waiting else events

    def start(self, client: str, clock: int) -> list[Event]:
        """
        Start the inspection when there is one, the rep otherwise.

        Args:
            client: Identifier of the client whose clock it is.
            clock: Date of the start.

        Returns:
            The events of the start.

        """
        if self.state is State.SCRAMBLED and self.options.countdown:
            self.require_no_demand()
            return [self.enter(State.INSPECTING, clock)]

        return super().start(client, clock)

    # What the cube does

    def move(
            self,
            move: str,
            clock: int,
            *,
            serial: int | None = None,
            arrival: int | None = None,
            history: bool = False,  # ruff: ignore[unused-method-parameter]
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

        return self.execute(DrillMove(move, clock, serial, arrival))

    @override
    def find_lead(self, clock: int | None = None) -> list[str]:
        """
        Find nothing: only the moves of the algorithm are compared.

        Args:
            clock: The date to look at, None for now.

        Returns:
            No rotation.

        """
        return []

    def rotation(self, move: str, clock: int) -> list[Event]:
        """
        Follow a rotation of the whole cube, a move like another one.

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

        return self.execute(DrillMove(move, clock))

    def execute(self, entry: DrillMove) -> list[Event]:
        """
        Compare a move, unless the rotation ahead of it is not known yet.

        Args:
            entry: The move or the rotation.

        Returns:
            What it changed, and what waited for it.

        """
        if self.attempt is None or not self.attempt.cubed:
            return []
        if self.state not in FOLLOWED_STATES:
            return []

        if not is_rotation(entry.move) and (
                self.queued or self.turning
        ):
            self.queued.append(entry)
            if entry.clock - self.queued[0].clock <= ROTATION_DELAY:
                return []
            # Never done: the move is compared to it, and is a wrong one
            entry = self.queued.pop(0)

        return [*self.compare(entry), *self.catch_up()]

    @property
    def turning(self) -> bool:
        """Tell whether a rotation comes next, that a gyroscope will tell."""
        return bool(self.holds) and self.progress.expected.is_rotation_move

    def catch_up(self) -> list[Event]:
        """
        Compare the moves which waited for a rotation.

        Returns:
            What they changed.

        """
        events: list[Event] = []
        while (
                self.queued
                and self.state in FOLLOWED_STATES
                and not self.turning
        ):
            events += self.compare(self.queued.pop(0))

        return events

    def read(self, move: str) -> Move:
        """
        Read a move as the solver does it.

        Args:
            move: The move, as the cube reports it.

        Returns:
            The move, a face being named by where it is by now.

        """
        algorithm = Algorithm([Move(move)])
        if is_rotation(move):
            return self.reorient(algorithm)[0]

        return translate_moves(
            parse_moves(ORIENTATION_FACE_MOVES[self.held]),
        )(algorithm)[0]

    def compare(self, entry: DrillMove) -> list[Event]:
        """
        Compare a move to the one expected.

        Args:
            entry: The move or the rotation.

        Returns:
            The start of the rep, its stop, or the end of the session.

        """
        move, clock, serial, arrival = entry
        events = self.run(clock) if self.state in READY_STATES else []

        self.record_move(move, clock, serial, arrival)

        expected = self.progress.expected
        executed = self.read(move)

        if not self.progress.follow(executed):
            return [
                *events,
                Event(CANCEL_TOPIC, {
                    'counter': self.counter,
                    'reason': Cancel.BAD_MOVE,
                    'move': str(executed),
                    'expected': str(expected),
                }),
                self.end(End.CLOSED),
            ]

        if self.progress.complete:
            # A rotation may be told after a move done during it
            events.append(self.finish(
                max(clock, self.current.moves[-1].clock),
            ))

        return events
