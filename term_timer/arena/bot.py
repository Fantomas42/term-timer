"""
A player nobody plays: the solution of the solver, at a chosen pace.

    python -m term_timer.arena.bot tt-arena://… --time 30

It is there for a human to play against someone, and is announced as a
bot. Always ready, it plays every match until the arena stops.
"""
import argparse
import asyncio
import logging
import sys
from contextlib import suppress
from random import SystemRandom
from typing import Any
from typing import Final

from cubing_algs.algorithm import Algorithm
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.solver import facelets_to_facelets_algorithm

from term_timer.bluetooth.replay import paced_moves
from term_timer.client.arena import ArenaClient
from term_timer.client.arena import ArenaGoneError
from term_timer.client.arena import ArenaUnreachableError
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.constants import SECOND
from term_timer.engine.cube import FollowedCube
from term_timer.engine.events import SCRAMBLE_TOPIC
from term_timer.engine.room import COUNTDOWN_TOPIC
from term_timer.engine.room import MATCH_RESULT_TOPIC
from term_timer.engine.room import ROOM_STATE_TOPIC
from term_timer.engine.room import Kind
from term_timer.engine.room import RoomPhase
from term_timer.logger import spawn
from term_timer.protocol.frames import MOVE_TOPIC
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.identity import Identity
from term_timer.protocol.invitation import Invitation

logger = logging.getLogger(__name__)

DEVICE: Final = 'Bot'

USUAL_TIME: Final = 30.0

# Percents a match may be faster, or slower, than the time asked for
USUAL_SPREAD: Final = 15.0

# The counter of the moves of a cube is on eight bits
SERIAL_CYCLE: Final = 256


class Bot:
    """A cube turned by the solver, and the connection it plays on."""

    def __init__(
            self, invitation: Invitation, *, name: str, time: float,
            spread: float = 0,
    ) -> None:
        """
        Prepare a bot, not connected yet.

        Args:
            invitation: The room it goes to.
            name: What it is called.
            time: Seconds it takes to solve, from the GO.
            spread: Percents a match may be away from that time, every
                time in between being as likely.

        """
        self.room = invitation.room
        self.time = time
        self.spread = spread
        self.random = SystemRandom()
        self.client = ArenaClient(
            'term-timer-bot', invitation, Identity.generate(),
            player=name, kind=Kind.BOT,
        )

        self.sid = ''
        self.cube = FollowedCube(SOLVED_FACELETS_3x3x3)
        self.serial = 0
        self.solving: asyncio.Task[None] | None = None

    @property
    def player(self) -> str:
        """Identifier of the bot."""
        return self.client.identity.public.player

    async def play(self) -> int | None:
        """
        Play until the arena closes the connection.

        Returns:
            The code it was closed with.

        """
        async with self.client:
            joined = await self.client.request('room.join', room=self.room)
            self.sid = joined['sid']
            await self.client.request(
                'source.attach', device={'name': DEVICE},
                facelets=self.cube.facelets,
            )
            await self.be_ready()

            try:
                while (event := await self.client.events.get()) is not None:
                    await self.react(
                        event['topic'], event['sid'], event['data'],
                    )
            except ArenaGoneError:
                # In the middle of a scramble, the end all the same
                logger.info('The arena is gone')
            finally:
                self.give_up()

        return self.client.opened.close_code

    async def react(self, topic: str, sid: str, data: dict[str, Any]) -> None:
        """
        Do what an event calls for.

        Args:
            topic: The topic.
            sid: The session it is about, empty for the room.
            data: What happened.

        """
        if topic == ROOM_STATE_TOPIC:
            if data['phase'] == RoomPhase.WAITING and any(
                    line['player'] == self.player and not line['ready']
                    for line in data['players']
            ):
                await self.be_ready()
        elif topic == MATCH_RESULT_TOPIC:
            if data['player'] == self.player:
                self.give_up()
        elif sid != self.sid:
            return
        elif topic == SCRAMBLE_TOPIC:
            self.give_up()
            await self.scramble(data['facelets'])
        elif topic == COUNTDOWN_TOPIC:
            self.give_up()
            if data['at'] is not None:
                self.solving = spawn(self.solve(data['at']), 'solve')

    async def be_ready(self) -> None:
        """Say that it wants to play."""
        try:
            await self.client.request('room.ready', ready=True)
        except ProtocolError as error:
            # Its cube is being taken back, or the room closes: the next
            # state of the room says more
            logger.warning('Not ready: %s', error)

    def path(self, facelets: str) -> Algorithm:
        """
        Find how to turn the cube from where it is.

        Args:
            facelets: The state to reach.

        Returns:
            The moves.

        """
        if self.cube.reached(facelets):
            return Algorithm()

        return facelets_to_facelets_algorithm(self.cube.facelets, facelets)

    async def scramble(self, facelets: str) -> None:
        """
        Scramble the cube, in no time.

        Args:
            facelets: The state to reach.

        """
        for move in self.path(facelets):
            await self.turn(str(move), self.client.clock())

    def draw_time(self) -> float:
        """
        Choose what the next solve takes.

        Returns:
            Its seconds.

        """
        away = self.spread / 100

        return self.time * self.random.uniform(1 - away, 1 + away)

    async def solve(self, go: int) -> None:
        """
        Solve the cube, the last move being on the time drawn.

        Args:
            go: Date of the GO, on the clock of the bot.

        """
        solution = self.path(SOLVED_FACELETS_3x3x3)
        pace = self.draw_time() / max(len(solution), 1)

        # The connection may close meanwhile, which ends the bot anyway
        with suppress(ArenaGoneError):
            for move, milliseconds in paced_moves(
                    solution, pace * 1000, [[0, pace]],
            ):
                date = go + milliseconds * MS_TO_NS_FACTOR
                await asyncio.sleep((date - self.client.clock()) / SECOND)
                await self.turn(move, max(date, self.client.clock()))

    async def turn(self, move: str, clock: int) -> None:
        """
        Turn the cube, and tell it.

        Args:
            move: The move.
            clock: Its date.

        """
        # Followed first: a match may end while the move is being sent
        self.cube.follow(move)
        self.serial = (self.serial + 1) % SERIAL_CYCLE

        await self.client.send(
            MOVE_TOPIC, move=move, clock=clock, serial=self.serial,
            cube_timestamp=clock // MS_TO_NS_FACTOR,
        )

    def give_up(self) -> None:
        """Stop solving, the cube staying as it is."""
        if self.solving is not None:
            self.solving.cancel()
            self.solving = None


def read_arguments(arguments: list[str]) -> argparse.Namespace:
    """
    Read the command line.

    Args:
        arguments: What follows the name of the program.

    Returns:
        The arguments.

    """
    parser = argparse.ArgumentParser(prog='python -m term_timer.arena.bot')
    parser.add_argument('link', help='the invitation, tt-arena://…')
    parser.add_argument(
        '--time', type=float, default=USUAL_TIME,
        help='seconds it takes to solve, %(default)s by default',
    )
    parser.add_argument(
        '--spread', type=float, default=USUAL_SPREAD,
        help='percents a match may be away from it, %(default)s by default',
    )
    parser.add_argument('--name', default='', help='what it is called')

    options = parser.parse_args(arguments)
    if options.time <= 0 or not 0 <= options.spread < 100:
        parser.error('a time over 0, and a spread from 0 to 100')

    return options


def main(arguments: list[str]) -> int:
    """
    Run a bot.

    Args:
        arguments: What follows the name of the program.

    Returns:
        The exit code.

    """
    options = read_arguments(arguments)
    try:
        bot = Bot(
            Invitation.read(options.link), time=options.time,
            spread=options.spread,
            name=options.name or f'Bot { options.time:g}',
        )
        asyncio.run(bot.play())
    except (
            ArenaGoneError, ArenaUnreachableError,
            BadRequestError, ProtocolError,
    ) as error:
        print(error, file=sys.stderr)  # ruff: ignore[print]
        return 1
    except KeyboardInterrupt:
        return 0

    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
