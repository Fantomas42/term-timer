"""
Checks of what no real solve can show, and of what few of them do.

The thresholds are set on recorded solves: ``python -m
benchmarks.match_checks`` runs these checks on the ones of the logs.
"""
import math
from collections.abc import Sequence
from itertools import pairwise
from statistics import fmean
from statistics import linear_regression
from statistics import pstdev
from typing import Final
from typing import NamedTuple

from cubing_algs.algorithm import Algorithm
from cubing_algs.constants import ORIENTATION_FACE_MOVES
from cubing_algs.move import Move
from cubing_algs.transform.optimize import optimize_double_moves
from cubing_algs.vcube import VCube

from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.constants import SECOND
from term_timer.engine.events import Reason
from term_timer.methods.base import FaceletAnalyser

# The counter of the moves of a cube is on eight bits
SERIAL_CYCLE: Final = 256

# How late a move may reach the server, compared to the promptest one. A
# cube asked for a move it lost holds the following ones: 4.7 seconds at
# worst on the recorded solves, before any network.
LATE_THRESHOLD: Final = 5 * SECOND

# What a player may have won on the arena, between the GO and their last
# move: more than a packet lost twice on a local network
DRIFT_THRESHOLD: Final = SECOND

# How long before the GO of the arena a move dated after the one of its
# player is believed, and how long before the GO a move heard after it may
# be dated. The two dates are the same instant, known through the network:
# far above the error made on it, far below an inspection.
GO_TOLERANCE: Final = SECOND // 2

# How far the clock of a cube may be from the one of its client: the worst
# one measured is wrong by 1.7 %
CLOCK_TOLERANCE: Final = 0.02

# What the radio adds to it, whatever the length of the solve
CLOCK_JITTER: Final = SECOND // 2

# Under it, nothing is said of a hand: the end of a solve is a formula
FEWEST_MOVES: Final = 15

# Deviation of the time between two moves over its mean: 0.65 at least on
# the recorded solves, 0 for a machine
LEAST_VARIATION: Final = 0.3

# Quarter turns per second, over a whole solve: 4.4 at most on the
# recorded ones, and nobody is known to hold that many
MOST_TPS: Final = 20

# Turns of a solution nobody finds in the time of an inspection: a solver
# needs 21 at most, the shortest recorded solve has 34
SOLVER_TURNS: Final = 25

# Among its last turns, the solution of a solver has a cross too
SOLVER_END: Final = 12

# A cross is looked for on every side
CROSS_ORIENTATIONS: Final = tuple(
    orientation for orientation in ORIENTATION_FACE_MOVES
    if orientation in {'UF', 'DF', 'FU', 'BU', 'RF', 'LF'}
)


class MatchMove(NamedTuple):
    """
    A move of a match, with all it takes to check it again.

    Attributes:
        move: The move or the rotation, as the cube reports it.
        clock: Its date, on the clock of the player.
        cube_timestamp: Its date on the clock of the cube, None when it
            did not say.
        serial: Counter of the cube, None when it did not say.
        history: Whether the cube told it after the fact.
        arrival: Date the arena received it at, None when nobody looked,
            and for a rotation.

    """

    move: str
    clock: int
    cube_timestamp: int | None = None
    serial: int | None = None
    history: bool = False
    arrival: int | None = None


class MoveChecks:
    """
    Watcher of the serials, the dates and the arrivals of the moves.

    Lateness is relative: the clock of the client and the one of the
    server share no origin, so the promptest move of the solve gives the
    offset between them, and the others are late compared to it.
    """

    def __init__(self) -> None:
        """Start with no move seen."""
        self.serials: set[int] = set()
        self.last_serial: int | None = None
        self.last_clock: int | None = None
        # The same, the moves told after the fact being left out
        self.live_clock: int | None = None
        self.offsets: list[int] = []
        self.backwards = False

    def follow(
            self,
            clock: int,
            serial: int | None,
            arrival: int | None,
            *,
            history: bool = False,
    ) -> None:
        """
        Write down one move.

        A move told after the fact is dated then, later than the ones
        that follow it: its date says nothing of theirs.

        Args:
            clock: Date of the move, on the clock of the source.
            serial: Counter of the cube, None when it did not say.
            arrival: Date the server received it at, on its own clock,
                None when nobody looked.
            history: Whether the cube told it after the fact.

        """
        self.last_clock = clock
        if not history:
            if self.live_clock is not None and clock < self.live_clock:
                self.backwards = True
            self.live_clock = clock

        if arrival is not None:
            self.offsets.append(arrival - clock)

        if serial is not None:
            self.follow_serial(serial)

    def follow_serial(self, serial: int) -> None:
        """
        Unroll the counter of the cube, and write the rank down.

        A move recovered after the fact comes with a smaller serial than
        the last one: the shortest way around the cycle tells a step
        back from a step forward.

        Args:
            serial: Counter of the cube, on eight bits.

        """
        last = serial if self.last_serial is None else self.last_serial
        half = SERIAL_CYCLE // 2
        rank = last + (serial - last + half) % SERIAL_CYCLE - half

        self.serials.add(rank)
        self.last_serial = max(rank, last)

    @property
    def reasons(self) -> tuple[Reason, ...]:
        """Everything impossible in the moves seen, empty when honest."""
        reasons: list[Reason] = []

        if self.serials:
            span = max(self.serials) - min(self.serials) + 1
            if len(self.serials) < span:
                reasons.append(Reason.SERIAL_GAP)

        if self.backwards:
            reasons.append(Reason.CLOCK_BACKWARDS)

        if (
                self.offsets
                and max(self.offsets) - min(self.offsets) > LATE_THRESHOLD
        ):
            reasons.append(Reason.LATE_BATCH)

        return tuple(reasons)


def measure_lead(moves: Sequence[MatchMove], at: int, go_date: int) -> int:
    """
    Measure what a player wins by their dates, compared to the arrivals.

    Only the end counts: moves held for a while in the middle of a solve
    change nothing to its time.

    Args:
        moves: The moves, in the order they were heard.
        at: The GO, on the clock of the player.
        go_date: The same, on the clock of the arena.

    Returns:
        How late the last move was heard, 0 when nobody looked.

    """
    last = moves[-1]
    if last.arrival is None:
        return 0

    return (last.arrival - go_date) - (last.clock - at)


def measure_drift(moves: Sequence[MatchMove]) -> float:
    """
    Measure how far the clock of the cube is from the one of its client.

    The slope of one against the other is looked at, the first and the last
    moves alone being at the mercy of the radio.

    Args:
        moves: The moves, those the cube did not date being left out.

    Returns:
        What they disagree by, for one, the share of the radio left out.

    """
    # Several moves told at once share a date, the one of the last of them
    dates = {
        move.clock: move.cube_timestamp * MS_TO_NS_FACTOR
        for move in moves if move.cube_timestamp is not None
    }
    if len(dates) < FEWEST_MOVES:
        return 0

    # Small numbers, for the slope to be exact
    start, origin = next(iter(dates.items()))
    slope = linear_regression(
        [clock - start for clock in dates],
        [date - origin for date in dates.values()],
    ).slope
    span = max(dates) - min(dates)

    return max(abs(slope - 1) - CLOCK_JITTER / span, 0)


def measure_variation(moves: Sequence[MatchMove]) -> float:
    """
    Measure how irregular a rhythm is.

    Args:
        moves: The moves, those told after the fact being left out.

    Returns:
        The deviation of the time between two moves over its mean, infinite
        without enough of them.

    """
    clocks = [move.clock for move in moves if not move.history]
    if len(clocks) < FEWEST_MOVES:
        return math.inf

    delays = [after - before for before, after in pairwise(clocks)]
    mean = fmean(delays)

    return pstdev(delays) / mean if mean > 0 else math.inf


def measure_speed(solution: Algorithm, moves: Sequence[MatchMove]) -> float:
    """
    Measure how fast a cube was turned.

    Args:
        solution: What was turned.
        moves: The same, with its dates.

    Returns:
        Quarter turns per second, 0 without enough of them.

    """
    turns = solution.metrics.qtm
    if turns < FEWEST_MOVES:
        return 0

    clocks = [move.clock for move in moves]

    return turns * SECOND / max(max(clocks) - min(clocks), 1)


def is_solver_like(solution: Algorithm, facelets: str) -> bool:
    """
    Tell whether a solution goes nowhere a human would.

    A human goes through a cross, whatever its side, and never finds as
    few turns. No cross means no pair either.

    Args:
        solution: What was turned.
        facelets: State the cube started from.

    Returns:
        True for a short solution, without a cross before its end.

    """
    turns = solution.transform(optimize_double_moves)
    if not FEWEST_MOVES <= len(turns) <= SOLVER_TURNS:
        return False

    cube = VCube(facelets, size=3, check=False)
    if has_cross(cube.state):
        return False
    for turn in turns[:-SOLVER_END]:
        cube.rotate(turn)
        if has_cross(cube.state):
            return False

    return True


def has_cross(facelets: str) -> bool:
    """
    Look for a cross on every side of a cube.

    Args:
        facelets: State of the cube.

    Returns:
        True when there is one.

    """
    analyser = FaceletAnalyser()

    for orientation in CROSS_ORIENTATIONS:
        cube = VCube(facelets, size=3, check=False)
        if turn := ORIENTATION_FACE_MOVES[orientation]:
            cube.rotate(turn)
        if analyser.check_step('Cross', cube.state, orientation):
            return True

    return False


def find_doubts(
        trace: Sequence[MatchMove],
        at: int,
        go_date: int,
        facelets: str,
        *,
        by_hand: bool,
) -> tuple[Reason, ...]:
    """
    Look for what makes an attempt doubtful.

    Args:
        trace: Its moves and its rotations, in the order they were heard.
        at: The GO, on the clock of the player.
        go_date: The same, on the clock of the arena.
        facelets: State the cube started from.
        by_hand: Whether a human solved it, a bot and an attempt given up
            having no hand to look at.

    Returns:
        What someone has to decide of, empty when nothing is odd.

    """
    moves = [line for line in trace if not Move(line.move).is_rotation_move]
    if not moves:
        return ()

    reasons = []
    if measure_drift(moves) > CLOCK_TOLERANCE:
        reasons.append(Reason.CLOCK_DRIFT)
    if (
            measure_lead(moves, at, go_date) > DRIFT_THRESHOLD
            or any(move.clock < at - GO_TOLERANCE for move in moves)
    ):
        reasons.append(Reason.ARRIVAL_DRIFT)

    if by_hand:
        turned = Algorithm([Move(line.move) for line in moves])
        if measure_variation(moves) < LEAST_VARIATION:
            reasons.append(Reason.REGULAR_CADENCE)
        if measure_speed(turned, moves) > MOST_TPS:
            reasons.append(Reason.TPS_OUT_OF_RANGE)
        if is_solver_like(turned, facelets):
            reasons.append(Reason.SOLVER_LIKE)

    return tuple(reasons)
