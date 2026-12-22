"""Checks of what no real solve can show."""
from typing import Final

from term_timer.constants import SECOND
from term_timer.engine.events import Reason

# The counter of the moves of a cube is on eight bits
SERIAL_CYCLE: Final = 256

# How late a move may reach the server, compared to the promptest one.
# Provisional: far above any hiccup of a local network, far below any
# solve. The batch building the arena sets it on recorded solves.
LATE_THRESHOLD: Final = 2 * SECOND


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
        self.offsets: list[int] = []
        self.backwards = False

    def follow(
            self,
            clock: int,
            serial: int | None,
            arrival: int | None,
    ) -> None:
        """
        Write down one move.

        Args:
            clock: Date of the move, on the clock of the source.
            serial: Counter of the cube, None when it did not say.
            arrival: Date the server received it at, on its own clock,
                None when nobody looked.

        """
        if self.last_clock is not None and clock < self.last_clock:
            self.backwards = True
        self.last_clock = clock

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
