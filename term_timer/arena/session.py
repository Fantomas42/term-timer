"""The session of a player, whose room decides."""
import time
from collections.abc import Callable
from typing import Any
from typing import Final
from typing import override

from term_timer.arena.options import DEVICE_LENGTH
from term_timer.arena.options import readable
from term_timer.engine.events import Event
from term_timer.engine.match import MatchEngine
from term_timer.engine.room import RoomEvent
from term_timer.hosting.session import HostedSession
from term_timer.hosting.session import Party
from term_timer.protocol.frames import CUBE_ROTATION_RE
from term_timer.protocol.frames import CUBE_TOPICS
from term_timer.protocol.frames import FACE_MOVE_RE
from term_timer.protocol.frames import HISTORY_TOPIC
from term_timer.protocol.frames import LINK_TOPIC
from term_timer.protocol.frames import ROTATION_TOPIC
from term_timer.protocol.frames import Fields

# Of a cube, the others only know whether it is there: they have the
# same scramble, and its moves would be a solution
HELD_TOPICS: Final = CUBE_TOPICS - {LINK_TOPIC}

# Nanoseconds a clock may count: three centuries
LATEST_CLOCK: Final = 2 ** 63 - 1

# Gives an input to the engine of a player, through the room
Conductor = Callable[
    [str, Callable[[MatchEngine], list[Event]]], list[RoomEvent],
]


class MatchSession(HostedSession):
    """
    A session whose attempts are the matches of a room.

    Nothing is drawn nor written here, and there is no decision: every
    input goes to the engine through the room, which tells what follows.
    """

    engine: MatchEngine

    def __init__(
            self,
            sid: str,
            player: str,
            conduct: Conductor,
            **hosting: Any,  # ruff: ignore[any-type]
    ) -> None:
        """
        Prepare a session, not opened yet.

        Args:
            sid: Identifier of the session.
            player: Whose session it is.
            conduct: How to give an input to its engine.
            hosting: What every session is hosted with.

        """
        super().__init__(sid, **hosting)

        self.player = player
        self.conduct = conduct

    @override
    def build_engine(self) -> MatchEngine:
        """
        Build the rules of the session.

        Returns:
            The engine, not opened yet.

        """
        return MatchEngine(self.request.rules)

    def change_hands(self, pilot: Party | None) -> None:
        """
        Go from a connection to another, the cube of the first being lost.

        Args:
            pilot: The new connection, None as long as there is none.

        """
        self.pilot = pilot
        if self.source is None:
            self.tell_info()
        else:
            self.forget_source('lost')

    @override
    async def act(self, given: Callable[[], list[Event]]) -> list[Event]:
        """
        Give the engine an input, and tell all that follows in the room.

        Args:
            given: The input.

        Returns:
            Every event of this session, already told.

        """
        return [
            Event(event.topic, event.data)
            for event in self.conduct(self.player, lambda _engine: given())
            if event.sid == self.sid
        ]

    @override
    async def attach(
            self, source: Party, device: dict[str, Any], facelets: str,
    ) -> None:
        """
        Take the cube of the player.

        Args:
            source: The client holding it.
            device: What it says of the cube, only its name being kept.
            facelets: State the cube is in.

        """
        name = readable(str(device.get('name', '')), DEVICE_LENGTH)
        await super().attach(source, {'name': name}, facelets)

    @override
    async def feed(self, cid: str, topic: str, data: Fields) -> None:
        """
        Take what a client sees of a cube.

        Args:
            cid: The client.
            topic: What it saw.
            data: What it says of it.

        """
        if topic == LINK_TOPIC:
            # The one topic the others read
            connected = data.flag('connected', default=True)
            reason = data.text('reason', 'opened' if connected else 'lost')
            data = Fields({
                'connected': connected,
                'reason': readable(reason, DEVICE_LENGTH),
            })

        await super().feed(cid, topic, data)

    @override
    async def follow(self, cid: str, topic: str, data: Fields) -> None:
        """
        Give a move to the engine, with all it takes to check it again.

        It is told to nobody: the end of the match publishes it.

        Args:
            cid: The client.
            topic: Whether it is a move or a rotation.
            data: What it says of it.

        """
        arrival = time.monotonic_ns()
        clock = data.integer('clock', minimum=0, maximum=LATEST_CLOCK)

        if topic == ROTATION_TOPIC:
            rotation = data.matching('move', CUBE_ROTATION_RE)
            await self.act(lambda: self.engine.rotation(rotation, clock))
            return

        move = data.matching('move', FACE_MOVE_RE)
        serial = (
            None if data.data.get('serial') is None
            else data.integer('serial', minimum=0)
        )
        # Some cubes only give the time between two moves, corrected with
        # their drift: it is no whole number any more
        cube_timestamp = (
            None if data.data.get('cube_timestamp') is None
            else round(data.number('cube_timestamp', 0))
        )

        await self.act(lambda: self.engine.move(
            move, clock, serial=serial, arrival=arrival,
            cube_timestamp=cube_timestamp,
            history=topic == HISTORY_TOPIC,
        ))

    @property
    @override
    def summary(self) -> dict[str, Any]:
        """What a client arriving late needs to know, and may."""
        summary = super().summary

        return {
            **summary,
            'snapshot': {
                topic: data for topic, data in summary['snapshot'].items()
                if topic not in HELD_TOPICS
            },
        }
