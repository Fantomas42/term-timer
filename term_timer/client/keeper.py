"""
The solves of a battle, given to the daemon of the player.

The arena keeps nothing and knows no daemon: only the client knows both.
A solve waits here until it is written, and the daemon writes twice
nothing it was given twice: what is not known to be written is sent again.
"""
import asyncio
import json
import logging
from http import HTTPStatus
from typing import Any
from typing import Final

from term_timer.client.writing import SolveWriter
from term_timer.client.writing import WritingError
from term_timer.protocol.frames import MATCH_KIND

logger = logging.getLogger(__name__)

NAME: Final = 'battle'


class SolveKeeper:
    """Solves waiting to be written."""

    def __init__(self) -> None:
        """Start without any."""
        self.writer = SolveWriter(NAME)
        self.solves: list[dict[str, Any]] = []
        self.written = 0
        self.lock = asyncio.Lock()

    def add(self, solve: dict[str, Any]) -> None:
        """
        Take a solve, not written yet.

        Args:
            solve: The solve, as the daemon takes it.

        """
        self.solves.append(solve)

    async def flush(self) -> str:
        """
        Have the solves written, the oldest first.

        One the daemon will never take holds the others back no more than
        the time of being refused.

        Returns:
            What prevents some from being written, empty when all are.

        """
        problem = ''
        async with self.lock:
            for solve in [*self.solves]:
                try:
                    await self.writer.converse(
                        'solves.add', {'kind': MATCH_KIND, 'solve': solve},
                    )
                except WritingError as error:
                    problem = str(error)
                    if error.status != HTTPStatus.BAD_REQUEST:
                        break
                else:
                    self.solves.remove(solve)
                    self.written += 1

        return problem

    def log_lost(self) -> None:
        """Leave what could not be written in the log, nowhere else."""
        for solve in self.solves:
            logger.error('Solve not written: %s', json.dumps(solve))
