"""How far the clock of a client is from the one of the arena."""
from collections import deque
from typing import Final
from typing import NamedTuple

from term_timer.constants import SECOND
from term_timer.protocol.frames import BadRequestError

# Asked one after the other when a client comes
FIRST_EXCHANGES: Final = 8

# Seconds between the ones that follow
CLOCK_PERIOD: Final = 5.0

# What is older says nothing any more: two clocks drift
MEMORY: Final = 60 * SECOND


class Exchange(NamedTuple):
    """
    A question, and its answer.

    Attributes:
        date: Date of the answer.
        duration: What it took, the error being at most half of it.
        offset: The clock of the client minus the one of the arena.

    """

    date: int
    duration: int
    offset: int


class ClientClock:
    """The clock of a client, known through the network."""

    def __init__(self) -> None:
        """Start with nothing known."""
        self.count = 0
        self.pending: dict[int, int] = {}
        self.exchanges: deque[Exchange] = deque()

    @property
    def opening(self) -> bool:
        """Tell whether the first questions are still to be asked."""
        return self.count < FIRST_EXCHANGES

    def ask(self, now: int) -> int:
        """
        Ask for the time.

        Args:
            now: The date.

        Returns:
            Number of the question.

        """
        self.pending = {
            ping: asked for ping, asked in self.pending.items()
            if now - asked <= MEMORY
        }
        self.count += 1
        self.pending[self.count] = now

        return self.count

    def tell(self, ping: int, clock: int, now: int) -> int:
        """
        Take an answer.

        The clock is taken for read halfway between the question and the
        answer.

        Args:
            ping: Number of the question.
            clock: The clock of the client.
            now: The date.

        Returns:
            The offset of the fastest exchange of the last minute.

        Raises:
            BadRequestError: Nothing was asked, or too long ago.

        """
        asked = self.pending.pop(ping, None)
        if asked is None:
            msg = f'No question { ping }'
            raise BadRequestError(msg)

        self.exchanges.append(
            Exchange(now, now - asked, clock - (asked + now) // 2),
        )
        while now - self.exchanges[0].date > MEMORY:
            self.exchanges.popleft()

        return min(
            self.exchanges, key=lambda exchange: exchange.duration,
        ).offset
