"""
Rules of a room: a battle, match after match, and who comes and goes.

A room has no clock. Every input carries the date it is given at, on the
monotonic clock of the arena, and ``deadline`` tells when the room has to
be looked at again if nothing happens before: whole battles are played in
simulated time.

Dates and durations are in nanoseconds, but for the rules, which are in
seconds.
"""
import math
import operator
from collections.abc import Callable
from collections.abc import Sequence
from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import field
from dataclasses import fields
from dataclasses import replace
from enum import StrEnum
from typing import Any
from typing import Final
from typing import NamedTuple

from cubing_algs.algorithm import Algorithm
from cubing_algs.constants import DEFAULT_CUBE_SIZE

from term_timer.constants import SECOND
from term_timer.engine.events import STEP_TOPIC
from term_timer.engine.events import BadInputError
from term_timer.engine.events import Draw
from term_timer.engine.events import End
from term_timer.engine.events import Event
from term_timer.engine.events import NotAllowedError
from term_timer.engine.events import NotFoundError
from term_timer.engine.events import NotHostError
from term_timer.engine.events import State
from term_timer.engine.events import WrongStateError
from term_timer.engine.match import Cause
from term_timer.engine.match import MatchEngine
from term_timer.engine.match import Outcome
from term_timer.engine.match import Ruling

ROOM_STATE_TOPIC: Final = 'room.state'
ROOM_RESULT_TOPIC: Final = 'room.result'
MATCH_START_TOPIC: Final = 'match.start'
MATCH_STATE_TOPIC: Final = 'match.state'
MATCH_RESULT_TOPIC: Final = 'match.result'
MATCH_END_TOPIC: Final = 'match.end'
MATCH_RULING_TOPIC: Final = 'match.ruling'
COUNTDOWN_TOPIC: Final = 'session.countdown'

# How long the seat of a lost player is kept
SEAT_DELAY: Final = 120 * SECOND

# How long a player who is not ready holds the next match, at most
HOLD_DELAY: Final = 120 * SECOND

# How long a room without any human stays open
EMPTY_DELAY: Final = 120 * SECOND

# The least an inspection put off lasts again: the GO is told ahead
SHORTEST_COUNTDOWN: Final = 3

FEWEST_PLAYERS: Final = 2

# What a snapshot of the room carries
ROOM_STICKY_TOPICS: Final = frozenset({
    ROOM_STATE_TOPIC, ROOM_RESULT_TOPIC,
    MATCH_START_TOPIC, MATCH_STATE_TOPIC, MATCH_END_TOPIC,
})

# Matches from which the best and the worst times are left out
TRIMMED_MATCHES: Final = 5

# Results left out: the best one, and the worst one
TRIMMED_RESULTS: Final = 2


class Kind(StrEnum):
    """What a player says they are."""

    HUMAN = 'human'
    BOT = 'bot'


class Role(StrEnum):
    """What someone does in a room."""

    PLAYER = 'player'
    SPECTATOR = 'spectator'


class RoomPhase(StrEnum):
    """Where a room stands."""

    WAITING = 'waiting'
    RUNNING = 'running'
    CLOSED = 'closed'


class MatchPhase(StrEnum):
    """Where a match stands."""

    SCRAMBLING = 'scrambling'
    INSPECTING = 'inspecting'
    SOLVING = 'solving'
    OVER = 'over'


class BattleEnd(StrEnum):
    """Why a battle is over."""

    COMPLETED = 'completed'
    ABANDONED = 'abandoned'


class RoomEvent(NamedTuple):
    """
    Something to tell about a room.

    Attributes:
        topic: What it is about.
        data: What there is to say.
        sid: The session it belongs to, empty for the room itself.
        private: Whether only the player of that session hears it.

    """

    topic: str
    data: dict[str, Any]
    sid: str = ''
    private: bool = False


@dataclass(frozen=True)
class Rules:
    """
    What changes a battle, the same for everyone, in seconds.

    Attributes:
        cube_size: Size of the cube.
        matches: How many a battle has.
        countdown: Length of the inspection.
        start_within: Left to scramble once a first human is done.
        finish_within: Left to solve once a first human is done.
        solve_within: What a scramble, or a solve, lasts at most.
        pause: Between two matches.

    """

    cube_size: int = DEFAULT_CUBE_SIZE
    matches: int = 5
    countdown: float = 15
    start_within: float = 30
    finish_within: float = 60
    solve_within: float = 300
    pause: float = 10

    def __post_init__(self) -> None:
        """
        Refuse a battle nobody could play, or that would never end.

        Raises:
            BadInputError: A rule makes no sense.

        """
        for rule in fields(self):
            value = getattr(self, rule.name)
            if (
                    isinstance(value, bool)
                    or not isinstance(
                        value, int if rule.type is int else (int, float),
                    )
                    or not 0 <= value < math.inf
            ):
                msg = f'Bad rule { rule.name }: { value !r}'
                raise BadInputError(msg)

        if self.cube_size != DEFAULT_CUBE_SIZE:
            msg = 'Only a 3x3x3 is played in a battle'
            raise BadInputError(msg)
        if self.countdown < SHORTEST_COUNTDOWN:
            msg = f'An inspection lasts { SHORTEST_COUNTDOWN } seconds at least'
            raise BadInputError(msg)
        if not all((
                self.matches, self.start_within,
                self.finish_within, self.solve_within,
        )):
            msg = 'A battle has matches, and time to play them'
            raise BadInputError(msg)


@dataclass
class Member:
    """
    Someone in the room.

    Attributes:
        player: Their identifier, the one of their key.
        name: What they are called, not always theirs alone.
        kind: Human or bot.
        role: Player or spectator.
        sid: Session of a player, empty for a spectator.
        engine: Rules of that session.
        ready: Whether they want to play on.
        offset: Their clock minus the one of the arena, None until it is
            measured.
        away: Date their seat is kept until, None when they are there.

    """

    player: str
    name: str
    kind: Kind
    role: Role
    sid: str = ''
    engine: MatchEngine | None = None
    ready: bool = False
    offset: int | None = None
    away: int | None = None

    @property
    def is_human(self) -> bool:
        """Tell whether it is a human, as far as they say."""
        return self.kind is Kind.HUMAN

    @property
    def can_play(self) -> bool:
        """Tell whether there is a cube, and a clock to date it with."""
        return (
            self.engine is not None
            and self.engine.cube is not None
            and self.offset is not None
        )


@dataclass
class Seat:
    """
    Place of a player in a battle, kept in the ranking once they left.

    Attributes:
        player: Their identifier.
        name: What they are called.
        kind: Human or bot.
        gone: Whether they gave it up, even if they came back to watch.
        outcomes: What each match was worth, in their order.

    """

    player: str
    name: str
    kind: Kind
    gone: bool = False
    outcomes: list[Outcome] = field(default_factory=list)


@dataclass
class Match:
    """
    One attempt for each player, on the same scramble.

    Attributes:
        name: Its identifier in the room.
        number: Its rank in the battle, from 1.
        seats: The places of its battle.
        began: Date the scramble was shown at.
        remaining: What the inspection still lasts.
        phase: Where it stands.
        first_scrambled: Whether a human is done with the scramble.
        spent: What each player used up of their time to scramble, once
            a first human was done.
        go_date: Date of the GO, on the clock of the arena.
        first_solved: Date a first human solved the cube at.
        over: Date the last result came at.
        outcomes: What it is worth, player after player.
        steps: The steps done so far, each with the session it is of.

    """

    name: str
    number: int
    seats: dict[str, Seat]
    began: int
    remaining: int
    phase: MatchPhase = MatchPhase.SCRAMBLING
    first_scrambled: bool = False
    spent: dict[str, int] = field(default_factory=dict)
    go_date: int = 0
    first_solved: int | None = None
    over: int = 0
    outcomes: dict[str, Outcome] = field(default_factory=dict)
    steps: list[dict[str, Any]] = field(default_factory=list)


def nanoseconds(seconds: float) -> int:
    """
    Read a rule.

    Args:
        seconds: The rule.

    Returns:
        The same in nanoseconds.

    """
    return round(seconds * SECOND)


def battle_average(times: list[int], matches: int) -> int | None:
    """
    Compute what a battle is won by.

    Args:
        times: Times of the matches played, 0 for a DNF.
        matches: How many the battle has.

    Returns:
        The average, 0 for a DNF, None when there is none yet.

    """
    trimmed = matches >= TRIMMED_MATCHES
    if len(times) <= (TRIMMED_RESULTS if trimmed else 0):
        return None

    counting = sorted(times, key=lambda time: time or math.inf)
    if trimmed:
        counting = counting[1:-1]

    return sum(counting) // len(counting) if all(counting) else 0


def rank_match(outcomes: dict[str, Outcome]) -> list[str]:
    """
    Rank the players of a match, from the fastest.

    Args:
        outcomes: What the match is worth, player after player.

    Returns:
        The players having a time that counts.

    """
    return sorted(
        (player for player, outcome in outcomes.items() if outcome.worth),
        key=lambda player: outcomes[player].worth,
    )


def rank_battle(seats: Sequence[Seat], matches: int) -> list[dict[str, Any]]:
    """
    Rank the players of a battle, from the best average.

    Two of them no time tells apart share the same rank.

    Args:
        seats: The players, gone ones included.
        matches: How many matches the battle has.

    Returns:
        One line per player, the first one first.

    """
    played = [
        [outcome.worth for outcome in seat.outcomes] for seat in seats
    ]
    fastest = [
        min(filter(None, times), default=0)
        for times in zip(*played, strict=True)
    ]

    lines = []
    for seat, times in zip(seats, played, strict=True):
        average = battle_average(times, matches)
        best = min(filter(None, times), default=0)
        lines.append(((average or math.inf, best or math.inf), {
            'player': seat.player,
            'name': seat.name,
            'average': average,
            'best': best,
            'wins': sum(
                bool(time) and time == first
                for time, first in zip(times, fastest, strict=True)
            ),
            'times': times,
        }))

    lines.sort(key=operator.itemgetter(0))
    scores = [score for score, _ in lines]

    return [
        {'rank': scores.index(score) + 1, **line} for score, line in lines
    ]


class Room:  # ruff: ignore[too-many-public-methods]
    """
    People gathered to play together, and their battle.

    The room holds the engine of each player and looks at them after each
    input: it is their states that make a match go on, never a client.

    Every input returns what there is to tell, in order. What was due
    before it is done first. A refused input raises ``EngineError`` and
    changes nothing by itself: what was due all the same is told by the
    next input, or by ``advance``, to be called after a refusal.

    The scrambles are drawn by whoever hosts the room. ``demand`` is a
    ``Draw`` as long as the next one is missing, answered by ``prepare``
    at any time: a match only starts once it has its scramble.
    """

    def __init__(
            self,
            code: str,
            name: str,
            rules: Rules,
            now: int,
            epoch: float = 0.0,
    ) -> None:
        """
        Open a room, nobody being there yet.

        Args:
            code: What the players type to come in.
            name: What it is called.
            rules: What changes its battles.
            now: Date of the opening.
            epoch: Wall clock when the clock of the dates was at zero, in
                seconds: the dates told to the clients are on it.

        """
        self.code = code
        self.name = name
        self.rules = rules
        self.now = now
        self.epoch = epoch

        self.phase = RoomPhase.WAITING
        self.host = ''
        # In the order they came
        self.members: dict[str, Member] = {}
        self.empty_since: int | None = now

        self.scramble: Algorithm | None = None

        # The battle under way, or the last one
        self.seats: dict[str, Seat] = {}
        self.match: Match | None = None
        # All those shown, for the host may judge them at any time
        self.matches: dict[str, Match] = {}

        # Last thing told of each topic carrying a state
        self.snapshot: dict[str, dict[str, Any]] = {}
        self.outbox: list[RoomEvent] = []

    # Who comes and goes

    def join(  # ruff: ignore[too-many-parameters]
            self,
            player: str,
            name: str,
            now: int,
            *,
            kind: Kind = Kind.HUMAN,
            role: Role = Role.PLAYER,
            sid: str = '',
            engine: MatchEngine | None = None,
    ) -> list[RoomEvent]:
        """
        Take someone in, or give them their place back.

        A player who is known takes their seat again as it was, their
        session and its engine included: the ones given are left unused.

        Args:
            player: Identifier of their key.
            name: What they are called.
            now: The date.
            kind: Human or bot.
            role: Player or spectator.
            sid: Session to give to a new player.
            engine: Rules of that session, not opened yet.

        Returns:
            What there is to tell.

        Raises:
            BadInputError: A new player comes without a session.
            WrongStateError: A battle is running, or the room is closed.

        """
        self.catch_up(now)

        member = self.members.get(player)

        if member is not None and member.role in {role, Role.PLAYER}:
            # The former connection may not be known to be dead yet: what
            # it held is lost all the same, its clock first
            self.disconnect(member)
            member.away = None
            return self.settle()

        if role is Role.PLAYER:
            if self.phase is RoomPhase.RUNNING:
                msg = 'A battle is running'
                raise WrongStateError(msg, self.phase)
            if engine is None or not sid:
                msg = 'A player needs a session'
                raise BadInputError(msg)
            engine.is_bot = kind is Kind.BOT

        if member is None:
            member = Member(player, name, kind, role)
            self.members[player] = member
        else:
            # Another connection has another clock
            self.disconnect(member)

        member.role = role
        member.away = None

        if role is Role.PLAYER and engine is not None:
            member.sid = sid
            member.engine = engine
            self.tell_room()
            self.relay(member, engine.open())

        return self.settle()

    def lose(self, player: str, now: int) -> list[RoomEvent]:
        """
        Take note of a connection that is gone, and keep the seat.

        Args:
            player: Who was behind it.
            now: The date.

        Returns:
            What there is to tell.

        """
        self.advance_to(now)

        member = self.members.get(player)
        if (
                self.phase is not RoomPhase.CLOSED
                and member is not None and member.away is None
        ):
            self.disconnect(member)
            member.away = self.now + SEAT_DELAY

        return self.settle()

    def leave(self, player: str, now: int) -> list[RoomEvent]:
        """
        Give a seat up.

        Args:
            player: Who leaves.
            now: The date.

        Returns:
            What there is to tell.

        """
        self.catch_up(now)
        self.release(self.find(player))

        return self.settle()

    def remove(self, host: str, player: str, now: int) -> list[RoomEvent]:
        """
        Make someone leave.

        Args:
            host: Who asks for it.
            player: Who has to go.
            now: The date.

        Returns:
            What there is to tell.

        Raises:
            NotAllowedError: The host asks for themselves.
            NotHostError: Someone else asks.

        """
        self.catch_up(now)

        if host != self.host:
            msg = 'Only the host removes someone'
            raise NotHostError(msg)

        member = self.find(player)
        if player == host:
            msg = 'The host leaves, and is not removed'
            raise NotAllowedError(msg)

        self.release(member)

        return self.settle()

    def judge(
            self,
            host: str,
            name: str,
            player: str,
            ruling: Ruling,
            now: int,
    ) -> list[RoomEvent]:
        """
        Decide of a result the checks leave to the host.

        They may change their mind, and judge a match of a former battle.

        Args:
            host: Who decides.
            name: The match.
            player: Whose result it is.
            ruling: What it is worth.
            now: The date.

        Returns:
            What there is to tell.

        Raises:
            NotAllowedError: There is nothing to decide of.
            NotFoundError: There is no such result.
            NotHostError: Someone else decides.

        """
        self.catch_up(now)

        if host != self.host:
            msg = 'Only the host judges a result'
            raise NotHostError(msg)

        match = self.matches.get(name)
        if match is None or player not in match.outcomes:
            msg = 'No such result'
            raise NotFoundError(msg)

        outcome = match.outcomes[player]
        if not outcome.is_doubtful:
            msg = 'There is nothing to judge in this result'
            raise NotAllowedError(msg)

        outcome = replace(outcome, ruling=ruling)
        match.outcomes[player] = outcome
        if match.phase is MatchPhase.OVER:
            match.seats[player].outcomes[match.number - 1] = outcome
        self.tell_ruling(match, player, ruling)

        return self.settle()

    # What the players do

    def tell_clock(
            self, player: str, offset: int, now: int,
    ) -> list[RoomEvent]:
        """
        Learn how far the clock of a player is.

        A GO already told is not told again: the next one will be more
        exact, this one is not moved under the hands of a player.

        Args:
            player: Whose clock it is.
            offset: That clock minus the one of the arena.
            now: The date.

        Returns:
            What there is to tell.

        """
        self.catch_up(now)
        self.find(player).offset = offset

        return self.settle()

    def set_ready(
            self, player: str, now: int, *, ready: bool,
    ) -> list[RoomEvent]:
        """
        Take the word of a player wanting to play, or to wait.

        Args:
            player: The player.
            now: The date.
            ready: Whether they want to play.

        Returns:
            What there is to tell.

        Raises:
            NotAllowedError: They cannot play.

        """
        self.catch_up(now)
        member = self.find(player)

        if member.role is not Role.PLAYER:
            msg = 'A spectator does not play'
            raise NotAllowedError(msg)
        if ready and not member.can_play:
            msg = 'A player needs a cube, and a clock'
            raise NotAllowedError(msg)

        member.ready = ready

        return self.settle()

    def act(
            self,
            player: str,
            given: Callable[[MatchEngine], list[Event]],
            now: int,
    ) -> list[RoomEvent]:
        """
        Give an input to the engine of a player.

        What was due is done first: a move arriving after the GO is
        judged after the GO, however late the room is looked at.

        Args:
            player: The player.
            given: The input.
            now: The date, on the clock of the arrivals of the moves.

        Returns:
            What it changed, for that player then for the others.

        Raises:
            NotAllowedError: It is a spectator.

        """
        self.catch_up(now)
        member = self.find(player)

        if member.engine is None:
            msg = 'A spectator has no cube'
            raise NotAllowedError(msg)

        self.relay(member, given(member.engine))

        return self.settle()

    # The program hosting the room

    @property
    def demand(self) -> Draw | None:
        """What the room needs and may not do itself."""
        if self.phase is RoomPhase.CLOSED or self.scramble is not None:
            return None

        return Draw()

    def prepare(self, scramble: Algorithm, now: int) -> list[RoomEvent]:
        """
        Answer ``Draw``, ahead of the match when possible.

        Args:
            scramble: The scramble of the next match.
            now: The date.

        Returns:
            What there is to tell.

        """
        self.scramble = scramble

        return self.advance(now)

    def shut(self, now: int) -> list[RoomEvent]:
        """
        Close the room whoever is there, the arena stopping.

        Args:
            now: The date.

        Returns:
            What there is to tell.

        """
        self.advance_to(now)

        if self.phase is not RoomPhase.CLOSED:
            self.close(End.STOPPED)

        return self.take()

    def advance(self, now: int) -> list[RoomEvent]:
        """
        Do all that is due at a date.

        Args:
            now: The date. One before the last given counts as the last.

        Returns:
            What there is to tell, nothing when nothing was due.

        """
        self.advance_to(now)

        return self.take()

    @property
    def deadline(self) -> int | None:
        """
        Date the room has to be looked at, if nothing happens before.

        None when only an input may change something. A date already
        reached is left out: what is still pending then waits for an
        input, the scramble for instance.
        """
        if self.phase is RoomPhase.CLOSED:
            return None

        dates = [
            member.away for member in self.members.values()
            if member.away is not None
        ]
        if self.empty_since is not None:
            dates.append(self.empty_since + EMPTY_DELAY)
        if self.match is not None:
            dates += self.match_dates(self.match)

        return min((date for date in dates if date > self.now), default=None)

    def match_dates(self, match: Match) -> list[int]:
        """
        List the dates a match changes at by itself.

        Args:
            match: The match under way, or the last one.

        Returns:
            The dates, reached or not.

        """
        if match.phase is MatchPhase.SCRAMBLING:
            return [
                self.scramble_limit(match, seat)
                for seat in self.late(match)
            ]
        if match.phase is MatchPhase.INSPECTING:
            return [match.go_date]
        if match.phase is MatchPhase.SOLVING:
            return [self.solve_limit(match)]
        if self.is_last(match):
            return []

        pause = self.pause_end(match)

        return [pause, pause + HOLD_DELAY]

    # What makes it go on

    def catch_up(self, now: int) -> None:
        """
        Do all that is due before an input, and see if it is late.

        Args:
            now: Date of the input.

        Raises:
            WrongStateError: The room is closed.

        """
        self.advance_to(now)

        if self.phase is RoomPhase.CLOSED:
            msg = 'The room is closed'
            raise WrongStateError(msg, self.phase)

    def settle(self) -> list[RoomEvent]:
        """
        Do all that an input made possible.

        Returns:
            What there is to tell, what was due before it included.

        """
        return self.advance(self.now)

    def advance_to(self, now: int) -> None:
        """
        Do all that is due at a date, and keep what there is to tell.

        Args:
            now: The date.

        """
        if self.phase is RoomPhase.CLOSED:
            return

        elapsed = max(now - self.now, 0)
        self.now += elapsed

        match = self.match
        if (
                match is not None
                and match.phase is MatchPhase.SCRAMBLING
                and match.first_scrambled
        ):
            # Nothing happened since the last look: whoever was late then
            # was late all along
            for seat in self.late(match):
                match.spent[seat.player] = (
                    match.spent.get(seat.player, 0) + elapsed
                )

        while self.step():
            continue

        self.tell_room()
        self.tell_match()

    def step(self) -> bool:
        """
        Do the next thing that is due.

        Returns:
            Whether there was one, another one being then possible.

        """
        if self.phase is RoomPhase.CLOSED:
            return False

        for member in self.members.values():
            if member.away is not None and member.away <= self.now:
                self.release(member)
                return True

        if any(
                member.is_human and member.away is None
                for member in self.members.values()
        ):
            self.empty_since = None
        elif self.empty_since is None:
            self.empty_since = self.now
        elif self.empty_since + EMPTY_DELAY <= self.now:
            self.close()
            return True

        if self.phase is RoomPhase.WAITING:
            return self.step_waiting()
        if self.match is None:
            return self.start_match()

        return {
            MatchPhase.SCRAMBLING: self.step_scrambling,
            MatchPhase.INSPECTING: self.step_inspecting,
            MatchPhase.SOLVING: self.step_solving,
            MatchPhase.OVER: self.step_over,
        }[self.match.phase](self.match)

    def step_waiting(self) -> bool:
        """
        Start a battle once everyone is ready.

        Returns:
            Whether it started.

        """
        players = self.players

        for member in players:
            # Ready is a promise nobody keeps without a cube
            member.ready = member.ready and member.can_play

        if (
                self.scramble is None
                or len(players) < FEWEST_PLAYERS
                or not all(member.ready for member in players)
        ):
            return False

        self.phase = RoomPhase.RUNNING
        self.match = None
        self.seats = {
            member.player: Seat(member.player, member.name, member.kind)
            for member in players
        }
        self.snapshot = {
            topic: data for topic, data in self.snapshot.items()
            if topic == ROOM_STATE_TOPIC
        }

        return True

    def start_match(self) -> bool:
        """
        Show everyone the next scramble.

        Holding a match is worth one match: everyone is ready again.

        Returns:
            Whether it started, a scramble being needed.

        """
        if self.scramble is None:
            return False

        scramble, self.scramble = self.scramble, None
        number = 1 if self.match is None else self.match.number + 1
        match = self.match = Match(
            name=f'm{ len(self.matches) + 1 }',
            number=number,
            seats=self.seats,
            began=self.now,
            remaining=nanoseconds(self.rules.countdown),
        )
        self.matches[match.name] = match
        self.snapshot.pop(MATCH_END_TOPIC, None)

        for member in self.players:
            member.ready = True

        self.tell_room()
        self.tell(MATCH_START_TOPIC, {
            'match': match.name,
            'number': number,
            'total': self.rules.matches,
        })

        for seat in self.seats.values():
            if seat.gone:
                self.give(match, seat, Outcome(Cause.LEFT))
            else:
                member, engine = self.playing_member(seat)
                self.relay(member, engine.play(scramble, number))

        return True

    def step_scrambling(self, match: Match) -> bool:
        """
        Wait for everyone to be scrambled.

        Args:
            match: The match under way.

        Returns:
            Whether something changed.

        """
        playing = self.playing(match)
        if not playing:
            self.end_match(match)
            return True

        late = self.late(match)

        if not match.first_scrambled:
            match.first_scrambled = any(
                seat.kind is Kind.HUMAN and seat not in late
                for seat in playing
            )

        for seat in late:
            if self.scramble_limit(match, seat) <= self.now:
                self.fail(match, seat, Cause.NOT_SCRAMBLED)
                return True

        if late:
            return False

        match.phase = MatchPhase.INSPECTING
        match.go_date = self.now + match.remaining
        self.tell_match()

        for seat in playing:
            member, engine = self.playing_member(seat)
            at = match.go_date + (member.offset or 0)
            seconds = match.remaining / SECOND
            self.relay(member, engine.inspect(at, match.go_date, seconds))
            self.count_down(member, seconds, at)

        return True

    def step_inspecting(self, match: Match) -> bool:
        """
        Wait for the GO, as long as everyone stays scrambled.

        A move heard a hair before the GO, and dated after it, is the GO
        for everyone: they were all told the same instant.

        Args:
            match: The match under way.

        Returns:
            Whether something changed.

        """
        playing = self.playing(match)
        if not playing:
            self.end_match(match)
            return True

        engines = [self.playing_member(seat)[1] for seat in playing]
        started = any(
            engine.state is State.SOLVING or engine.outcome is not None
            for engine in engines
        )

        if started or match.go_date <= self.now:
            match.phase = MatchPhase.SOLVING
            self.tell_match()
            for seat in playing:
                member, engine = self.playing_member(seat)
                if engine.state is State.INSPECTING:
                    self.relay(member, engine.go())
            return True

        if self.late(match):
            self.put_off(match)
            return True

        return False

    def put_off(self, match: Match) -> None:
        """
        Suspend the inspection of everyone, someone having turned.

        Args:
            match: The match under way.

        """
        match.remaining = max(
            match.go_date - self.now, nanoseconds(SHORTEST_COUNTDOWN),
        )
        match.phase = MatchPhase.SCRAMBLING
        self.tell_match()

        for seat in self.playing(match):
            member, engine = self.playing_member(seat)
            if engine.state is State.INSPECTING:
                self.relay(member, engine.hold())
            self.count_down(member, match.remaining / SECOND, None)

    def step_solving(self, match: Match) -> bool:
        """
        Wait for everyone to be done.

        Args:
            match: The match under way.

        Returns:
            Whether something changed.

        """
        playing = self.playing(match)
        if not playing:
            self.end_match(match)
            return True

        for seat in playing:
            _, engine = self.playing_member(seat)
            if engine.outcome is None:
                continue
            if (
                    match.first_solved is None
                    and seat.kind is Kind.HUMAN
                    and engine.outcome.cause is Cause.SOLVED
            ):
                match.first_solved = self.now
            self.give(match, seat, engine.outcome)
            return True

        if self.solve_limit(match) <= self.now:
            self.fail(match, playing[0], Cause.TOO_LONG)
            return True

        return False

    def end_match(self, match: Match) -> None:
        """
        Publish what was held back, and where the battle stands.

        Args:
            match: The match everyone has a result of.

        """
        match.phase = MatchPhase.OVER
        match.over = self.now

        for seat in self.seats.values():
            seat.outcomes.append(match.outcomes[seat.player])

        self.tell_match()
        self.tell(MATCH_END_TOPIC, {
            'match': match.name,
            'ranking': rank_match(match.outcomes),
            'standings': self.standings,
            'solves': [
                {'player': player, **outcome.as_solve}
                for player, outcome in match.outcomes.items()
            ],
        })

    def step_over(self, match: Match) -> bool:
        """
        Go for the next match, or end the battle.

        Args:
            match: The match that is over.

        Returns:
            Whether something changed.

        """
        if self.is_last(match):
            self.end_battle(match)
            return True

        pause = self.pause_end(match)
        if self.now < pause or (
                self.holding and self.now < pause + HOLD_DELAY
        ):
            return False

        return self.start_match()

    def end_battle(self, match: Match) -> None:
        """
        Announce who won, and wait for a return match.

        Args:
            match: The last match played.

        """
        self.phase = RoomPhase.WAITING

        for member in self.players:
            member.ready = False

        self.tell(ROOM_RESULT_TOPIC, {
            'standings': self.standings,
            'reason': (
                BattleEnd.COMPLETED if match.number >= self.rules.matches
                else BattleEnd.ABANDONED
            ),
        })

    # Who is there

    def find(self, player: str) -> Member:
        """
        Look for someone.

        Args:
            player: Their identifier.

        Returns:
            Who they are.

        Raises:
            NotFoundError: They are not in the room.

        """
        member = self.members.get(player)
        if member is None:
            msg = f'{ player } is not in the room'
            raise NotFoundError(msg)

        return member

    def disconnect(self, member: Member) -> None:
        """
        Forget what a connection held: its cube, and its clock.

        Args:
            member: Who was behind it.

        """
        member.offset = None
        if member.engine is not None:
            self.relay(member, member.engine.lose_source())

    def release(self, member: Member) -> None:
        """
        Let someone go, the seat of a player being given up.

        Args:
            member: Who goes.

        """
        match, engine = self.match, member.engine

        if engine is not None:
            if match is not None:
                for seat in self.playing(match):
                    if seat.player == member.player:
                        self.fail(match, seat, Cause.LEFT)
            self.relay(member, engine.close())
            if member.player in self.seats:
                self.seats[member.player].gone = True

        del self.members[member.player]

    def close(self, reason: End = End.CLOSED) -> None:
        """
        Close the room, nobody being there to play any more.

        Args:
            reason: What ends the sessions of the players.

        """
        self.phase = RoomPhase.CLOSED

        for member in self.players:
            if member.engine is not None:
                self.relay(member, member.engine.close(reason))

        self.tell_room()

    @property
    def players(self) -> list[Member]:
        """Those who play, in the order they came."""
        return [
            member for member in self.members.values()
            if member.role is Role.PLAYER
        ]

    @property
    def holding(self) -> list[str]:
        """Those the next match waits for."""
        return [member.player for member in self.players if not member.ready]

    def elect_host(self) -> None:
        """Give the room a host, the oldest human who is there."""
        if self.host in self.members:
            return

        humans = [
            member for member in self.members.values() if member.is_human
        ]
        # Someone away is better than nobody
        humans.sort(key=lambda member: member.away is not None)

        self.host = humans[0].player if humans else ''

    # Where a match stands

    def playing(self, match: Match) -> list[Seat]:
        """
        List those a match has no result for yet.

        Args:
            match: The match.

        Returns:
            Their seats.

        """
        return [
            seat for seat in self.seats.values()
            if seat.player not in match.outcomes
        ]

    def playing_member(self, seat: Seat) -> tuple[Member, MatchEngine]:
        """
        Find who holds a seat, and the engine they play with.

        Args:
            seat: The seat of someone who did not leave.

        Returns:
            Who it is, and their engine.

        Raises:
            RuntimeError: They have none.

        """
        member = self.members[seat.player]
        if member.engine is None:
            msg = f'{ seat.player } plays without an engine'
            raise RuntimeError(msg)

        return member, member.engine

    def late(self, match: Match) -> list[Seat]:
        """
        List those the inspection waits for.

        A player whose clock is unknown is one: the GO could not be told
        to them.

        Args:
            match: The match being scrambled.

        Returns:
            Their seats.

        """
        late = []
        for seat in self.playing(match):
            member, engine = self.playing_member(seat)
            if member.offset is None or not engine.is_scrambled:
                late.append(seat)

        return late

    def scramble_limit(self, match: Match, seat: Seat) -> int:
        """
        Date a player has to be scrambled by.

        ``solve_within`` holds whatever happens, false starts included: a
        player turning again and again would put the GO off for ever.

        Args:
            match: The match being scrambled.
            seat: The player, who is late.

        Returns:
            The date, as long as they stay late.

        """
        limit = match.began + nanoseconds(self.rules.solve_within)
        if not match.first_scrambled:
            return limit

        left = nanoseconds(self.rules.start_within) - match.spent.get(
            seat.player, 0,
        )

        return min(limit, self.now + left)

    def solve_limit(self, match: Match) -> int:
        """
        Date the cube has to be solved by.

        Args:
            match: The match being solved.

        Returns:
            The date.

        """
        limit = match.go_date + nanoseconds(self.rules.solve_within)
        if match.first_solved is None:
            return limit

        return min(
            limit,
            match.first_solved + nanoseconds(self.rules.finish_within),
        )

    def pause_end(self, match: Match) -> int:
        """
        Date the next match starts at, if nobody holds it.

        Args:
            match: The match that is over.

        Returns:
            The date.

        """
        return match.over + nanoseconds(self.rules.pause)

    def is_last(self, match: Match) -> bool:
        """
        Tell whether the battle ends with a match.

        Args:
            match: The match under way.

        Returns:
            True after the last one, or with a single player left.

        """
        left = sum(not seat.gone for seat in self.seats.values())

        return (
            self.phase is not RoomPhase.RUNNING
            or match.number >= self.rules.matches
            or left < FEWEST_PLAYERS
        )

    @property
    def standings(self) -> list[dict[str, Any]]:
        """The battle so far."""
        return rank_battle([*self.seats.values()], self.rules.matches)

    def fail(self, match: Match, seat: Seat, cause: Cause) -> None:
        """
        End a match for a player, without a time.

        Args:
            match: The match under way.
            seat: The player.
            cause: What ends it.

        """
        member, engine = self.playing_member(seat)

        self.relay(member, engine.fail(cause))
        self.give(match, seat, engine.outcome or Outcome(cause))

    # What there is to tell

    def take(self) -> list[RoomEvent]:
        """
        Hand over what there is to tell.

        Returns:
            The events, in order.

        """
        events, self.outbox = self.outbox, []

        return events

    def tell(self, topic: str, data: dict[str, Any]) -> None:
        """
        Tell something about the room.

        Args:
            topic: What it is about.
            data: What there is to say.

        """
        if topic in ROOM_STICKY_TOPICS:
            self.snapshot[topic] = data

        self.outbox.append(RoomEvent(topic, data))

    def tell_change(self, topic: str, data: dict[str, Any]) -> None:
        """
        Tell a state, unless it is the one told last.

        Args:
            topic: What it is about.
            data: The state.

        """
        if self.snapshot.get(topic) != data:
            self.tell(topic, data)

    def relay(self, member: Member, events: list[Event]) -> None:
        """
        Pass on what the engine of a player decided.

        Args:
            member: The player.
            events: The events.

        """
        self.outbox += [
            RoomEvent(topic, data, member.sid) for topic, data in events
        ]
        if self.match is not None:
            self.match.steps += [
                {'sid': member.sid, **data} for topic, data in events
                if topic == STEP_TOPIC
            ]

    def count_down(
            self, member: Member, seconds: float, at: int | None,
    ) -> None:
        """
        Tell a player when the GO is, on their own clock.

        Args:
            member: The player, the only one to hear it.
            seconds: What the inspection still lasts.
            at: Date of the GO, None when it is put off.

        """
        self.outbox.append(RoomEvent(
            COUNTDOWN_TOPIC, {'seconds': seconds, 'at': at},
            member.sid, private=True,
        ))

    def give(self, match: Match, seat: Seat, outcome: Outcome) -> None:
        """
        Give a player their result.

        Args:
            match: The match under way.
            seat: The player.
            outcome: What the match is worth.

        """
        match.outcomes[seat.player] = outcome

        self.tell(
            MATCH_RESULT_TOPIC, self.spell_result(match, seat.player, outcome),
        )

    def tell_ruling(self, match: Match, player: str, ruling: Ruling) -> None:
        """
        Tell what the host decided, and what it changes.

        Whoever comes later hears of the match, and of the battle, as they
        are from now on.

        Args:
            match: The match.
            player: Whose result it is.
            ruling: What it is worth.

        """
        ranking = rank_match(match.outcomes)
        standings = rank_battle([*match.seats.values()], self.rules.matches)

        if match.seats is self.seats:
            for topic in (MATCH_END_TOPIC, ROOM_RESULT_TOPIC):
                if topic in self.snapshot:
                    self.snapshot[topic] = {
                        **self.snapshot[topic], 'standings': standings,
                    }
            end = self.snapshot.get(MATCH_END_TOPIC)
            if end is not None and end['match'] == match.name:
                end['ranking'] = ranking

        self.tell(MATCH_RULING_TOPIC, {
            'match': match.name,
            'player': player,
            'ruling': ruling,
            'ranking': ranking,
            'standings': standings,
        })

    @staticmethod
    def spell_result(
            match: Match, player: str, outcome: Outcome,
    ) -> dict[str, Any]:
        """
        Spell what a match is worth for a player.

        Args:
            match: The match.
            player: The player.
            outcome: What it is worth.

        Returns:
            The data of the event telling it.

        """
        return {
            'match': match.name,
            'player': player,
            'time': outcome.time,
            'flag': outcome.flag,
            'cause': outcome.cause,
            'verdict': outcome.verdict,
            'reasons': [*outcome.reasons],
            'ruling': outcome.ruling,
        }

    @property
    def results(self) -> list[dict[str, Any]]:
        """
        The results of the match under way, or of the last one.

        They are told one after the other, and no snapshot has them: this
        is for whoever comes in the middle.
        """
        if self.match is None:
            return []

        return [
            self.spell_result(self.match, player, outcome)
            for player, outcome in self.match.outcomes.items()
        ]

    @property
    def steps(self) -> list[dict[str, Any]]:
        """The steps of that same match, for whoever missed them."""
        return [] if self.match is None else [*self.match.steps]

    def tell_room(self) -> None:
        """Tell who is there, when it changed."""
        self.elect_host()

        self.tell_change(ROOM_STATE_TOPIC, {
            'room': self.code,
            'name': self.name,
            'phase': self.phase,
            'host': self.host,
            'rules': asdict(self.rules),
            'players': [
                {
                    'player': member.player,
                    'name': member.name,
                    'kind': member.kind,
                    'role': member.role,
                    'ready': member.ready,
                    'sid': member.sid or None,
                    'away': self.stamp(member.away),
                }
                for member in self.members.values()
            ],
        })

    def tell_match(self) -> None:
        """Tell where the match stands, when it changed."""
        match = self.match
        if match is None or self.phase is RoomPhase.CLOSED:
            return

        until: int | None = None
        waiting: list[str] = []

        if match.phase is MatchPhase.SCRAMBLING:
            late = self.late(match)
            waiting = [seat.player for seat in late]
            until = max(
                (self.scramble_limit(match, seat) for seat in late),
                default=None,
            )
        elif match.phase is MatchPhase.INSPECTING:
            until = match.go_date
        elif match.phase is MatchPhase.SOLVING:
            waiting = [seat.player for seat in self.playing(match)]
            until = self.solve_limit(match)
        elif not self.is_last(match):
            waiting = self.holding
            until = self.pause_end(match) + (HOLD_DELAY if waiting else 0)

        self.tell_change(MATCH_STATE_TOPIC, {
            'match': match.name,
            'phase': match.phase,
            'until': self.stamp(until),
            'waiting': waiting,
        })

    def stamp(self, date: int | None) -> float | None:
        """
        Spell a date the way the clients read it.

        Args:
            date: The date, on the clock of the arena.

        Returns:
            Epoch seconds, None without a date.

        """
        return None if date is None else self.epoch + date / SECOND
