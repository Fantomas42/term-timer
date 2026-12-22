"""
The clients of the sessions made on one scramble: daily and ghost.

A race is a solving session whose attempts share a scramble. The daemon
finds it, elects the ghost to beat and gives its times; what is added
here is a header, and the review of the scramble at the end.
"""
import logging
from argparse import Namespace
from pathlib import Path
from typing import Any
from typing import Final

from term_timer.bluetooth.replay import load_scramble_replay
from term_timer.client.connection import DaemonGoneError
from term_timer.client.cube import CubeSource
from term_timer.client.launcher import LaunchError
from term_timer.client.review import print_scramble_review
from term_timer.client.review import race_header
from term_timer.client.solve import SolveClient
from term_timer.constants import DAILY_DIRECTORY
from term_timer.constants import GHOST_EMOJI
from term_timer.constants import GHOSTS_DIRECTORY
from term_timer.engine.race import join_reference
from term_timer.exceptions import ReplayError
from term_timer.interface.stats import cube_name
from term_timer.protocol.frames import INFO_TOPIC
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import Kind
from term_timer.protocol.frames import ProtocolError
from term_timer.solve import Solve

logger = logging.getLogger(__name__)

# What names a race that cannot be run, by what the daemon says of it
EXCUSES: Final[dict[str, str]] = {
    ErrorCode.NOT_FOUND: '',
    ErrorCode.NOT_ALLOWED: '🤔 ',
}


class RaceClient(SolveClient):
    """A session whose attempts are all made on one scramble."""

    directory: Path

    def __init__(
            self,
            options: Namespace,
            request: dict[str, Any],
            cube: CubeSource | None = None,
    ) -> None:
        """
        Prepare a race, nothing being started yet.

        Args:
            options: The command line.
            request: Options of the session, as the daemon takes them.
            cube: The cube of the routine this session is a step of.

        """
        super().__init__(options, request, cube=cube)

        # Read once the scramble is known, the replay having to solve it
        self.replaying = bool(options.replay)

    @property
    def title(self) -> str:
        """What the race is called, at its beginning."""
        raise NotImplementedError

    @property
    def closing_title(self) -> str:
        """What the race is called, at its end."""
        raise NotImplementedError

    @property
    def race(self) -> dict[str, Any]:
        """What is raced, as the daemon tells it."""
        race: dict[str, Any] = self.info['race']

        return race

    def announce(self) -> bool:
        """
        Name the race and the time to beat.

        Returns:
            Whether it can be run: a replay of another scramble cannot.

        Raises:
            LaunchError: The daemon left without a word.

        """
        try:
            self.drain()
        except DaemonGoneError as error:
            msg = 'The daemon left, see its log.'
            raise LaunchError(msg) from error
        self.info = self.snapshot[INFO_TOPIC]

        try:
            self.replay = load_scramble_replay(
                self.options.replay, self.race['scramble'],
            )
        except ReplayError as error:
            self.screen.say(f'😱 { error }')
            self.code = 1
            return False

        super().announce()
        self.screen.console.print(
            race_header(self.title, self.race['time']),
        )

        return True

    def build_solve(self, data: dict[str, Any], rank: int) -> Solve:
        """
        Make a solve of what is stored.

        Args:
            data: The solve, as it is stored.
            rank: Its rank among the attempts.

        Returns:
            The solve, linked to the page of its race.

        """
        solve = super().build_solve(data, rank)
        solve.directory = self.directory

        return solve

    async def summarize(self) -> None:
        """
        Review the scramble, all its attempts included.

        Leaving a race shows what reading it again later would. There is
        nothing to compare as long as it has one attempt.
        """
        if self.chained:
            await super().summarize()
            return

        await self.screen.wipe()
        if not self.info:
            return

        stack = [*await self.read_history()]
        # Neither a free play nor a solve no disk took is in there
        known = {
            (data['date'], data['time'], data['scramble']) for data in stack
        }
        stack += [
            data for solve in self.solves
            if (
                (data := solve.as_save)['date'], data['time'],
                data['scramble'],
            ) not in known
        ]

        if len(stack) > 1:
            print_scramble_review(
                self.options,
                [
                    self.build_solve(data, rank)
                    for rank, data in enumerate(stack, 1)
                ],
                self.closing_title,
            )


class DailyClient(RaceClient):
    """The scramble of a day."""

    kind = Kind.DAILY
    directory = DAILY_DIRECTORY

    @property
    def title(self) -> str:
        """What the race is called, at its beginning."""
        return f'[daily]📅 Daily Scramble - { self.info["name"] }[/daily]'

    @property
    def closing_title(self) -> str:
        """What the race is called, at its end."""
        return f'Daily summary on { cube_name(self.options.cube) }'


class GhostClient(RaceClient):
    """The scramble of a former solve."""

    kind = Kind.GHOST
    directory = GHOSTS_DIRECTORY

    @property
    def title(self) -> str:
        """What the race is called, at its beginning."""
        return (
            f'[ghost]{ GHOST_EMOJI } Ghost Race - '
            f'Scramble { self.race["label"] }[/ghost]'
        )

    @property
    def closing_title(self) -> str:
        """What the race is called, at its end."""
        return f'Summary on Ghost { self.race["label"] }'

    @staticmethod
    def excuse(error: Exception) -> str:
        """
        Say why there is no session.

        Args:
            error: What went wrong.

        Returns:
            The message.

        """
        if isinstance(error, ProtocolError) and error.code in EXCUSES:
            return f'{ EXCUSES[error.code] }{ error }'

        return SolveClient.excuse(error)

    async def ask_history(self, name: str) -> list[Any]:
        """
        Ask the daemon for the attempts on the scramble.

        Args:
            name: Key of the scramble.

        Returns:
            The attempts, oldest first, the reference being one of them
            even when nothing was written yet.

        """
        logger.info('Reading the attempts on %s', name)
        found = await self.daemon.request('ghosts.get', **{
            option: value for option, value in self.request.items()
            if option in {
                'cube_size', 'reference', 'sessions', 'excluded', 'devices',
            }
        })

        return join_reference(found['solves'], found['solve'])
