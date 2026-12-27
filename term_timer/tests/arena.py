"""A room played in simulated time, its players and their cubes."""
from typing import Any
from typing import Final

from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube

from term_timer.constants import SECOND
from term_timer.engine.events import Event
from term_timer.engine.match import MatchEngine
from term_timer.engine.room import Kind
from term_timer.engine.room import Role
from term_timer.engine.room import Room
from term_timer.engine.room import RoomEvent
from term_timer.engine.room import Rules
from term_timer.engine.session import SessionOptions

MS: Final = SECOND // 1000

SCRAMBLES: Final = ("R U R' U'", 'F D L', 'B U2 R', 'L2 F R', "D' R2 B")

# Wall clock of the arena when its own was at zero
EPOCH: Final = 1000.0


def seconds(count: float) -> int:
    """
    Spell a duration the way the rooms count.

    Returns:
        The duration in nanoseconds.

    """
    return round(count * SECOND)


class Table:
    """A room, a clock moved by hand, and everything told."""

    def __init__(
            self, rules: Rules | None = None, *, steps: bool = False,
    ) -> None:
        """
        Open a room.

        Args:
            rules: Rules of the battle, the usual ones by default.
            steps: Whether the steps of the solves are watched.

        """
        self.rules = rules or Rules()
        self.now = seconds(50)
        self.room = Room('K7QM', 'Test', self.rules, self.now, EPOCH)
        self.steps = steps
        self.drawn = 0
        self.told: list[RoomEvent] = []
        # Clock of each player, far from the one of the arena
        self.offsets: dict[str, int] = {}

    def hear(self, events: list[RoomEvent]) -> list[RoomEvent]:
        """
        Write down what was told, and draw the scramble asked for.

        Returns:
            Every event, those of the scramble included.

        """
        heard = [*events]
        while self.room.demand is not None:
            scramble = SCRAMBLES[self.drawn % len(SCRAMBLES)]
            self.drawn += 1
            heard += self.room.prepare(parse_moves(scramble), self.now)

        self.told += heard

        return heard

    def engine(self, player: str) -> MatchEngine:
        """
        Look at the engine of a player.

        Returns:
            The engine.

        Raises:
            AssertionError: They have none.

        """
        engine = self.room.members[player].engine
        if engine is None:
            msg = f'{ player } does not play'
            raise AssertionError(msg)

        return engine

    # Who comes and goes

    def join(
            self, player: str, *, bot: bool = False, watch: bool = False,
    ) -> list[RoomEvent]:
        """
        Bring someone in, without a cube yet.

        Returns:
            What was told.

        """
        options = SessionOptions(
            total=self.rules.matches, show_steps=self.steps,
        )

        return self.hear(self.room.join(
            player, player.title(), self.now,
            kind=Kind.BOT if bot else Kind.HUMAN,
            role=Role.SPECTATOR if watch else Role.PLAYER,
            sid='' if watch else f's-{ player }',
            engine=None if watch else MatchEngine(options),
        ))

    def plug(self, player: str) -> list[RoomEvent]:
        """
        Give a player a clock, and a solved cube.

        Returns:
            What was told.

        """
        offset = self.offsets.setdefault(
            player, seconds(1000 * (len(self.offsets) + 1)),
        )
        cube = VCube()

        return [
            *self.hear(self.room.tell_clock(player, offset, self.now)),
            *self.hear(self.room.act(
                player,
                lambda engine: engine.attach(player, cube.state, 'GAN'),
                self.now,
            )),
        ]

    def ready(self, *players: str) -> None:
        """Make players ready."""
        for player in players:
            self.hear(self.room.set_ready(player, self.now, ready=True))

    def battle(self, *humans: str, bots: tuple[str, ...] = ()) -> None:
        """Start a battle, up to its first scramble."""
        for player in (*humans, *bots):
            self.join(player, bot=player in bots)
            self.plug(player)
        self.ready(*humans, *bots)

    # Time and cubes

    def wait(self, duration: float) -> list[RoomEvent]:
        """
        Let time pass, the room being woken when it asked to.

        Returns:
            What was told.

        """
        end = self.now + seconds(duration)
        heard = []
        while (date := self.room.deadline) is not None and date <= end:
            self.now = date
            heard += self.hear(self.room.advance(date))
        self.now = end

        return [*heard, *self.hear(self.room.advance(end))]

    def turn(
            self, player: str, moves: str, *,
            step: int = 0, late: int = 0,
    ) -> list[RoomEvent]:
        """
        Turn the cube of a player.

        Args:
            player: The player.
            moves: The moves.
            step: Time before each of them.
            late: How long they take to reach the arena.

        Returns:
            What was told.

        """
        heard = []
        for move in moves.split():
            self.wait(step / SECOND)
            clock = self.now + self.offsets[player]
            self.now += late

            def turned(
                    engine: MatchEngine, move: str = move,
                    clock: int = clock, arrival: int = self.now,
            ) -> list[Event]:
                return engine.move(move, clock, arrival=arrival)

            heard += self.hear(self.room.act(player, turned, self.now))

        return heard

    def path(self, player: str) -> str:
        """
        Read what is shown to a player who scrambles.

        Returns:
            The moves to do.

        """
        shown = [
            event.data['oriented'] for event in self.told
            if event.topic == 'session.scramble'
            and event.sid == f's-{ player }'
        ]

        return str(shown[-1])

    def scramble(self, *players: str) -> None:
        """Scramble the cubes of players, in no time."""
        for player in players:
            self.turn(player, self.path(player))

    def start(self, *players: str) -> None:
        """Scramble the cubes of everyone, and wait for the GO."""
        self.scramble(*players)
        self.wait(self.rules.countdown)

    def solution(self, player: str) -> str:
        """
        Find how to solve the match.

        Returns:
            The scramble, undone.

        """
        scramble = self.engine(player).current.scramble

        return ' '.join(
            str(move.inverted) for move in reversed(scramble)
        )

    def solve(self, player: str) -> list[RoomEvent]:
        """
        Solve the cube of a player, in no time.

        Returns:
            What was told.

        """
        return self.turn(player, self.solution(player))

    # What was told

    def data(self, topic: str, player: str = '') -> list[dict[str, Any]]:
        """
        Read what was told of a topic.

        Args:
            topic: The topic.
            player: Whose session, or whom it is about.

        Returns:
            The data, in order.

        """
        return [
            event.data for event in self.told
            if event.topic == topic and (
                not player
                or event.sid == f's-{ player }'
                or event.data.get('player') == player
            )
        ]

    @property
    def phase(self) -> str:
        """Phase of the match, as it was told."""
        return str(self.room.snapshot['match.state']['phase'])

    @property
    def causes(self) -> dict[str, str]:
        """How the match under way ended, for those it did for."""
        match = self.room.match
        if match is None:
            return {}

        return {
            player: str(outcome.cause)
            for player, outcome in match.outcomes.items()
        }
