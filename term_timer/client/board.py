"""
What a player knows of a battle, and what their screen makes of it.

It is told every event of the arena and keeps the last word on each thing.
It draws nothing and asks for nothing: a view is asked for, and drawn
elsewhere.
"""
import math
from collections.abc import Iterable
from typing import Any
from typing import Final

from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.constants import SECOND
from term_timer.engine.events import STEP_TOPIC
from term_timer.engine.events import Reason
from term_timer.engine.match import Cause
from term_timer.engine.match import Judgment
from term_timer.engine.match import Ruling
from term_timer.engine.room import MATCH_END_TOPIC
from term_timer.engine.room import MATCH_RESULT_TOPIC
from term_timer.engine.room import MATCH_RULING_TOPIC
from term_timer.engine.room import MATCH_START_TOPIC
from term_timer.engine.room import MATCH_STATE_TOPIC
from term_timer.engine.room import ROOM_RESULT_TOPIC
from term_timer.engine.room import ROOM_STATE_TOPIC
from term_timer.engine.room import TRIMMED_MATCHES
from term_timer.engine.room import TRIMMED_RESULTS
from term_timer.engine.room import BattleEnd
from term_timer.engine.room import Kind
from term_timer.engine.room import MatchPhase
from term_timer.engine.room import Role
from term_timer.engine.room import RoomPhase
from term_timer.engine.steps import tracked_groups
from term_timer.formatter import format_duration
from term_timer.formatter import format_time
from term_timer.interface.screens.battle import BattleView
from term_timer.interface.screens.battle import Condition
from term_timer.interface.screens.battle import Doubt
from term_timer.interface.screens.battle import Lobby
from term_timer.interface.screens.battle import Mark
from term_timer.interface.screens.battle import MatchView
from term_timer.interface.screens.battle import Rival
from term_timer.interface.screens.battle import Score
from term_timer.interface.screens.battle import Seat
from term_timer.interface.screens.battle import Standing
from term_timer.interface.screens.battle import Verdict
from term_timer.interface.screens.battle import Watched
from term_timer.interface.screens.battle import WatchView
from term_timer.interface.screens.battle import Who
from term_timer.interface.screens.reconstruction import step_colours
from term_timer.protocol.frames import INFO_TOPIC

STATE_TOPIC: Final = 'session.state'
SCRAMBLE_TOPIC: Final = 'session.scramble'
PROGRESS_TOPIC: Final = 'session.progress'

# What a match without a time is worth, in the words of the screen
CAUSES: Final[dict[str, str]] = {
    Cause.STOPPED: 'stopped by hand',
    Cause.NOT_SCRAMBLED: 'not scrambled in time',
    Cause.TOO_LONG: 'out of time',
    # The one of the cube, or the one of the player to the arena
    Cause.LOST: 'link lost',
    Cause.LEFT: 'left',
}

# What the checks saw, in the words of the screen
REASONS: Final[dict[str, str]] = {
    Reason.SERIAL_GAP: 'a move is missing',
    Reason.CLOCK_BACKWARDS: 'dates go backwards',
    Reason.LATE_BATCH: 'moves received together',
    Reason.CLOCK_DRIFT: 'cube and dates disagree',
    Reason.ARRIVAL_DRIFT: 'arrivals and dates disagree',
    Reason.REGULAR_CADENCE: 'too regular',
    Reason.TPS_OUT_OF_RANGE: 'too fast',
    Reason.SOLVER_LIKE: 'solution of a solver',
}

# States of a cube waiting for the GO
SCRAMBLED_STATES: Final = frozenset({'scrambled', 'inspecting'})

# The steps of a pair, whichever it is, start with it
PAIRS: Final = 'F2L'

# How long a host waits for their bots: past it, one did not start
BOTS_DELAY: Final = 5 * SECOND


def step_part(name: str) -> str:
    """
    Tell which part of a solve a step is of.

    Args:
        name: The step.

    Returns:
        The part: the pairs, done in any order, are a single one.

    """
    return PAIRS if name.startswith(f'{ PAIRS } ') else name


class BattleBoard:  # ruff: ignore[too-many-public-methods]
    """The room, its match and its players, as last told."""

    def __init__(self, player: str) -> None:
        """
        Know nothing yet.

        Args:
            player: Identifier of the player in front of the screen.

        """
        self.player = player

        self.room: dict[str, Any] = {}
        self.match: dict[str, Any] = {}
        # Where the match stands
        self.stand: dict[str, Any] = {}
        # Of each player, those who left included
        self.known: dict[str, dict[str, Any]] = {}
        self.results: dict[str, dict[str, Any]] = {}
        # What the host may judge in the battle, by match then by player
        self.doubts: dict[tuple[str, str], dict[str, Any]] = {}
        # Last word on the end of a match, and on the one of a battle
        self.ends: dict[str, dict[str, Any]] = {}

        # The bots a host asked for, how long they are waited for, and those
        # who came, even if they left since
        self.invited = 0
        self.patience = 0
        self.bots: set[str] = set()

        # Of each session
        self.infos: dict[str, dict[str, Any]] = {}
        self.states: dict[str, str] = {}
        self.scrambles: dict[str, str] = {}
        self.progress: dict[str, dict[str, Any]] = {}
        self.steps: dict[str, list[dict[str, Any]]] = {}

    # What is told

    def read(
            self, snapshot: dict[str, dict[str, Any]],
            sessions: Iterable[dict[str, Any]],
            results: Iterable[dict[str, Any]] = (),
            steps: Iterable[dict[str, Any]] = (),
    ) -> None:
        """
        Learn where the room stands, on coming in or on coming back.

        What was known is forgotten, but for the names: a part of it may
        have changed without being told.

        Args:
            snapshot: Last word on each topic of the room.
            sessions: The sessions of its players, the same way.
            results: What the match shown is worth so far.
            steps: The steps done in it, each with its session.

        """
        self.match, self.stand = {}, {}
        for former in (
                self.results, self.doubts, self.ends, self.infos,
                self.states, self.scrambles, self.progress, self.steps,
        ):
            former.clear()

        for topic, data in snapshot.items():
            self.take(topic, '', data)
        for result in results:
            self.take(MATCH_RESULT_TOPIC, '', result)
        for step in steps:
            self.take(STEP_TOPIC, step['sid'], step)
        for session in sessions:
            told = session['snapshot']
            for topic in (
                    INFO_TOPIC, SCRAMBLE_TOPIC, PROGRESS_TOPIC, STATE_TOPIC,
            ):
                if topic in told:
                    self.take(topic, session['sid'], told[topic])

    def take(self, topic: str, sid: str, data: dict[str, Any]) -> None:
        """
        Keep what an event tells.

        Args:
            topic: Its topic.
            sid: The session it is about, empty for the room.
            data: What happened.

        """
        if topic == ROOM_STATE_TOPIC:
            self.room = data
            self.known.update({
                line['player']: line for line in data['players']
            })
            self.bots.update(
                line['player'] for line in data['players']
                if line['kind'] == Kind.BOT
            )
        elif topic == MATCH_START_TOPIC:
            self.match, self.stand = data, {}
            self.ends.clear()
            if data['number'] == 1:
                self.doubts.clear()
            for former in (self.results, self.progress, self.steps):
                former.clear()
        elif topic == MATCH_STATE_TOPIC:
            self.stand = data
        elif topic == MATCH_RESULT_TOPIC:
            self.take_result(data)
        elif topic == MATCH_RULING_TOPIC:
            self.take_ruling(data)
        elif topic == MATCH_END_TOPIC:
            self.ends[topic] = data
        elif topic == ROOM_RESULT_TOPIC:
            self.stand = {}
            self.ends[topic] = data
        else:
            self.take_session(topic, sid, data)

    def invite_bots(self, count: int, now: int) -> None:
        """
        Note that bots are on their way.

        Args:
            count: How many the host asked for.
            now: The date.

        """
        self.invited = count
        self.patience = now + BOTS_DELAY

    def take_result(self, data: dict[str, Any]) -> None:
        """
        Keep what the match is worth for a player.

        Args:
            data: The result.

        """
        self.results[data['player']] = data
        if data['time'] and (
                data['verdict'] != Judgment.VERIFIED
                or data['cause'] == Cause.STOPPED
        ):
            self.doubts[data['match'], data['player']] = {
                **data, 'number': self.match['number'],
            }

    def take_ruling(self, data: dict[str, Any]) -> None:
        """
        Keep what the host made of a result.

        The rankings told already are corrected. A match of a former battle
        changes nothing to this one.

        Args:
            data: The ruling.

        """
        doubt = self.doubts.get((data['match'], data['player']))
        if doubt is None:
            return

        doubt['ruling'] = data['ruling']
        shown = data['match'] == self.match['match']
        if shown:
            self.results[data['player']] = {
                **self.results[data['player']], 'ruling': data['ruling'],
            }
        for topic, end in self.ends.items():
            self.ends[topic] = {**end, 'standings': data['standings']}
        if shown and MATCH_END_TOPIC in self.ends:
            self.ends[MATCH_END_TOPIC]['ranking'] = data['ranking']

    def take_session(self, topic: str, sid: str, data: dict[str, Any]) -> None:
        """
        Keep what an event tells of a session.

        Args:
            topic: Its topic.
            sid: The session.
            data: What happened.

        """
        if topic == INFO_TOPIC:
            self.infos[sid] = data
        elif topic == STATE_TOPIC:
            self.states[sid] = data['state']
        elif topic == SCRAMBLE_TOPIC:
            self.progress.pop(sid, None)
            self.scrambles[sid] = data.get('scramble', '')
        elif topic == PROGRESS_TOPIC:
            self.progress[sid] = data
        elif topic == STEP_TOPIC:
            self.steps.setdefault(sid, []).append(data)

    # Where the room stands

    @property
    def players(self) -> list[dict[str, Any]]:
        """Those who play, in the order they came."""
        return [
            line for line in self.room.get('players', [])
            if line['role'] == Role.PLAYER
        ]

    @property
    def others(self) -> list[dict[str, Any]]:
        """The same, without the one in front of the screen."""
        return [
            line for line in self.players if line['player'] != self.player
        ]

    @property
    def guests(self) -> list[dict[str, Any]]:
        """Everyone but the one in front of the screen, players first."""
        return [*self.others, *(
            line for line in self.watchers if line['player'] != self.player
        )]

    @property
    def watchers(self) -> list[dict[str, Any]]:
        """Those who only watch."""
        return [
            line for line in self.room.get('players', [])
            if line['role'] != Role.PLAYER
        ]

    @property
    def mine(self) -> dict[str, Any]:
        """What the room says of the one in front of the screen."""
        return next((
            line for line in self.players if line['player'] == self.player
        ), {})

    @property
    def is_ready(self) -> bool:
        """Tell whether the player wants to play on."""
        return bool(self.mine.get('ready'))

    def expects_bots(self, now: int) -> bool:
        """
        Tell whether being ready would start the battle without some bots.

        Args:
            now: The date.

        Returns:
            True as long as one is still to come, and may do so.

        """
        return len(self.bots) < self.invited and now < self.patience

    def spell_bots(self, now: int) -> str:
        """
        Tell which bots are not there.

        Args:
            now: The date.

        Returns:
            A sentence, empty when they all came.

        """
        came = len(self.bots)
        if came >= self.invited:
            return ''
        if self.expects_bots(now):
            return (
                f'Waiting for the bots, { came } of { self.invited } '
                'are here.'
            )
        missing = self.invited - came

        return (
            f'{ missing } bot{ "s" if missing > 1 else "" } '
            f'of { self.invited } did not come.'
        )

    @property
    def is_host(self) -> bool:
        """Tell whether the player may remove someone."""
        return bool(self.room.get('host') == self.player)

    @property
    def pending(self) -> list[dict[str, Any]]:
        """What the host did not judge yet, the oldest first."""
        return [
            doubt for doubt in self.doubts.values() if not doubt['ruling']
        ]

    @property
    def is_waiting(self) -> bool:
        """Tell whether no battle is under way."""
        phase: str = self.room.get('phase', RoomPhase.WAITING)

        return phase != RoomPhase.RUNNING

    @property
    def humans(self) -> list[str]:
        """The other humans who are in the room."""
        return [
            line['player'] for line in self.room.get('players', [])
            if line['kind'] == Kind.HUMAN and line['player'] != self.player
        ]

    @property
    def phase(self) -> str:
        """Where the match stands, empty without one."""
        return '' if self.is_waiting else str(self.stand.get('phase', ''))

    @property
    def is_paused(self) -> bool:
        """Tell whether another match follows the one that is over."""
        return (
            self.phase == MatchPhase.OVER
            and self.stand['until'] is not None
        )

    @property
    def title(self) -> str:
        """What the match is called."""
        return f'Match { self.count }'

    @property
    def count(self) -> str:
        """Rank of the match in the battle, empty without one."""
        if not self.match or self.is_waiting:
            return ''

        return f'{ self.match["number"] }/{ self.match["total"] }'

    @property
    def holders(self) -> list[str]:
        """Names of the others who are waited for."""
        return [
            self.name(player) for player in self.stand.get('waiting', [])
            if player != self.player
        ]

    def left(self, now: float) -> int | None:
        """
        Count the seconds left where the match stands.

        Args:
            now: Wall clock of the arena.

        Returns:
            The seconds, None without a limit.

        """
        until = self.stand.get('until')

        return None if until is None else max(math.ceil(until - now), 0)

    # Who they are

    def name(self, player: str) -> str:
        """
        Name a player.

        Args:
            player: Their identifier.

        Returns:
            What they are called.

        """
        return str(self.known.get(player, {}).get('name', '?'))

    def who(self, player: str, *, there: bool = False) -> Who:
        """
        Present a player.

        Args:
            player: Their identifier.
            there: Whether to tell who they are in the room.

        Returns:
            The player, told as a bot everywhere.

        """
        mine = player == self.player
        roles = [
            role for role, held in (
                ('you', mine),
                ('host', player == self.room.get('host')),
            ) if held and there
        ]
        if self.known.get(player, {}).get('kind') == Kind.BOT:
            roles.append('bot')

        return Who(self.name(player), mine, tuple(roles))

    def cube(self, sid: str) -> str:
        """
        Name the cube of a session.

        Args:
            sid: The session.

        Returns:
            Its name, empty without a cube.

        """
        source = self.infos.get(sid, {}).get('source')
        if source is None:
            return ''

        return source.get('device') or 'Cube'

    # What there is to draw

    def lobby(self, advice: str) -> Lobby:
        """
        Show who is there, and who is ready.

        Args:
            advice: What to do.

        Returns:
            The room.

        """
        rules = self.room['rules']
        matches = rules['matches']

        return Lobby(
            self.room['room'],
            f'{ matches } match{ "es" if matches > 1 else "" }, '
            f'inspection { rules["countdown"]:g}s, '
            f'pause { rules["pause"]:g}s, best { self.rule } wins',
            tuple(
                Seat(
                    self.who(line['player'], there=True),
                    self.cube(line['sid']),
                    self.presence(line),
                )
                for line in (*self.players, *self.watchers)
            ),
            advice,
        )

    @property
    def rule(self) -> str:
        """What a whole battle is won by."""
        return self.spell_rule(self.room['rules']['matches'])

    def spell_rule(self, played: int) -> str:
        """
        Name what ranks the players.

        Args:
            played: How many matches count, those left out included.

        Returns:
            The name cubers give it, for a battle played to its end only.

        """
        if played == 1:
            return 'time'
        if TRIMMED_MATCHES <= played == self.room['rules']['matches']:
            return f'Ao{ played }'

        return f'average of { played }'

    def presence(self, line: dict[str, Any]) -> Condition:
        """
        Tell whether a player is ready.

        Args:
            line: What the room says of them.

        Returns:
            Where they stand.

        """
        if line['away'] is not None:
            return Condition('bad', 'away')
        if line['role'] != Role.PLAYER:
            return Condition('none', 'watching')
        if line['ready']:
            return Condition('good', 'ready')
        if not self.cube(line['sid']):
            return Condition('none', 'no cube')

        return Condition('none', 'not ready')

    def scramblers(self) -> tuple[Rival, ...]:
        """
        Tell where the others are of their scramble.

        Returns:
            The others.

        """
        rivals = []
        for line in self.others:
            who, sid = self.who(line['player']), line['sid']
            state = self.states.get(sid, '')
            progress = self.progress.get(sid)
            condition = self.absence(line)
            if condition is None and state in SCRAMBLED_STATES:
                condition = Condition('good', 'scrambled')
            elif condition is None and progress is None:
                condition = Condition('wait', 'scrambling')
            if condition is not None or progress is None:
                rivals.append(Rival(who, condition))
            else:
                rivals.append(Rival(
                    who, done=progress['done'], total=progress['total'],
                ))

        return tuple(rivals)

    def absence(self, line: dict[str, Any]) -> Condition | None:
        """
        Tell why a player is out of the match, if they are.

        Args:
            line: What the room says of them.

        Returns:
            Where they stand, None as long as they play.

        """
        result = self.results.get(line['player'])
        if line['away'] is not None:
            return Condition('bad', 'away')
        if result is not None and result['cause'] != Cause.SOLVED:
            return Condition('bad', CAUSES.get(result['cause'], 'DNF'))
        if self.states.get(line['sid']) == 'init' and result is None:
            return Condition('bad', 'no cube')

        return None

    def solvers(self) -> tuple[Rival, ...]:
        """
        Tell where the others are of their solve.

        Returns:
            The others.

        """
        rivals = []
        own = self.results.get(self.player, {})
        for line in self.others:
            player, sid = line['player'], line['sid']
            who, steps = self.who(player), self.steps.get(sid, [])
            result = self.results.get(player)
            condition = self.absence(line)
            if condition is not None:
                rivals.append(Rival(who, condition))
            elif result is not None:
                arrived = own.get('cause') == Cause.SOLVED
                rivals.append(Rival(
                    who, Condition('good', 'solved'), time=result['time'],
                    gap=own['time'] - result['time'] if arrived else None,
                ))
            elif steps:
                names = [step['name'] for step in steps]
                rivals.append(Rival(
                    who, step=names[-1], colour=step_colours(names)[-1],
                    time=steps[-1]['time'], gap=self.gap(steps),
                ))
            else:
                rivals.append(Rival(who, Condition('wait', 'solving')))

        return tuple(rivals)

    def gap(self, steps: list[dict[str, Any]]) -> int | None:
        """
        Compare a player to the one in front of the screen.

        Args:
            steps: The steps they did.

        Returns:
            What was lost on them at the last step both did, None when
            there is none.

        """
        own = {
            step['name']: step['time']
            for step in self.steps.get(self.mine.get('sid') or '', [])
        }

        return next((
            own[step['name']] - step['time']
            for step in reversed(steps) if step['name'] in own
        ), None)

    def parts(self, sid: str) -> list[str]:
        """
        List the parts of a solve, the ones done included.

        Args:
            sid: The session of who solves.

        Returns:
            Their names, those of the method of the player first.

        """
        method = self.infos.get(sid, {}).get('options', {}).get('method', '')
        names = [
            *(step.name for group in tracked_groups(method) for step in group),
            *(step['name'] for step in self.steps.get(sid, [])),
        ]

        return [*dict.fromkeys(map(step_part, names))]

    def watch_view(self, left: str) -> WatchView:
        """
        Show everyone solving, to who only watches.

        Args:
            left: How long it may last, empty as long as nothing presses.

        Returns:
            The match.

        """
        columns = tuple(dict.fromkeys(
            part for line in self.players for part in self.parts(line['sid'])
        ))
        first = self.leader

        return WatchView(
            self.title, columns,
            tuple(self.watched(line, columns, first) for line in self.players),
            left,
        )

    def watched(
            self, line: dict[str, Any], columns: Iterable[str], first: str,
    ) -> Watched:
        """
        Show a player solving.

        Args:
            line: What the room says of them.
            columns: The parts of a solve to tell.
            first: Session of the one ahead, empty without any.

        Returns:
            What they did.

        """
        sid = line['sid']
        marks: dict[str, Mark] = {}
        for step in self.steps.get(sid, []):
            part = step_part(step['name'])
            done = marks[part].done + 1 if part in marks else 1
            marks[part] = Mark(step['time'], done if part == PAIRS else 0)

        result = self.results.get(line['player'])
        condition = self.absence(line)
        time = 0
        if condition is None and result is not None:
            condition = Condition('good', 'solved')
            time = result['time']

        return Watched(
            self.who(line['player']),
            tuple(marks.get(part) for part in columns),
            condition or Condition('wait', 'solving'), time,
            self.behind(sid, first),
        )

    @property
    def leader(self) -> str:
        """Session of the one ahead: the first done, or the most advanced."""
        ranks = {}
        for line in self.players:
            result = self.results.get(line['player'])
            steps = self.steps.get(line['sid'], [])
            if self.absence(line) is not None:
                continue
            if result is not None:
                ranks[line['sid']] = (0, 0, result['time'])
            elif steps:
                ranks[line['sid']] = (1, -len(steps), steps[-1]['time'])

        return min(ranks, key=ranks.__getitem__, default='')

    def behind(self, sid: str, first: str) -> int | None:
        """
        Compare a player to the one ahead.

        Pairs are done in any order: the second one of a player is
        compared to the second one of the other, whichever they are.

        Args:
            sid: Session of the player.
            first: Session of the one ahead.

        Returns:
            What they lost at the last step both did, None when nothing
            compares.

        """
        if sid == first or not first:
            return None

        times = {
            line['sid']: self.results[line['player']]['time']
            for line in self.players
            if line['player'] in self.results and self.absence(line) is None
        }
        if sid in times and first in times:
            return int(times[sid] - times[first])

        both = [*zip(
            self.steps.get(sid, []), self.steps.get(first, []), strict=False,
        )]
        if not both:
            return None
        own, other = both[-1]
        if step_part(own['name']) != step_part(other['name']):
            # Another method
            return None

        return int(own['time'] - other['time'])

    def go_date(self) -> float | None:
        """
        Find when the time started, for who was not told the GO.

        Only the end of the solves is told: it is the GO and the longest
        solve allowed or, once a first human is done, what the others have
        left.

        Returns:
            The date on the wall clock of the arena, None out of a solve.

        """
        until = self.stand.get('until')
        if self.phase != MatchPhase.SOLVING or until is None:
            return None

        rules = self.room['rules']
        lasts = float(rules['solve_within'])
        for player, result in self.results.items():
            if (
                    result['cause'] == Cause.SOLVED
                    and self.known[player]['kind'] == Kind.HUMAN
            ):
                lasts = min(
                    lasts, result['time'] / SECOND + rules['finish_within'],
                )
                break

        return float(until) - lasts

    def own_solve(self, end: dict[str, Any]) -> dict[str, Any] | None:
        """
        Take the solve of the player out of the end of a match.

        Args:
            end: What the arena tells of it.

        Returns:
            The solve as the daemon takes it, without its date, None when
            it has no time.

        """
        result = self.results.get(self.player)
        sid = self.mine.get('sid') or ''
        scramble = self.scrambles.get(sid, '')
        moves: list[dict[str, Any]] = next((
            solve.get('moves', []) for solve in end.get('solves', [])
            if solve['player'] == self.player
        ), [])
        if result is None or not result['time'] or not (moves and scramble):
            return None

        first = moves[0]['clock']

        return {
            'time': result['time'],
            'scramble': scramble,
            'moves': ' '.join(
                f'{ move["move"] }@'
                f'{ max(move["clock"] - first, 0) // MS_TO_NS_FACTOR }'
                for move in moves
            ),
            'device': self.cube(sid),
        }

    @property
    def arrival(self) -> str:
        """What the match was worth for the player, its rank included."""
        result = self.results[self.player]
        if result['cause'] != Cause.SOLVED:
            return f'DNF, { CAUSES.get(result["cause"], "no time") }'

        ahead = sum(
            other['cause'] == Cause.SOLVED and other['time'] < result['time']
            for other in self.results.values()
        )
        place = 'the first' if not ahead else f'number { ahead + 1 }'

        return f'You are { place }, { format_time(result["time"]).strip() }'

    @staticmethod
    def score_condition(result: dict[str, Any]) -> Condition:
        """
        Tell what is thought of a result.

        Args:
            result: The result.

        Returns:
            The verdict, or why there is no time.

        """
        if result['ruling'] == Ruling.ACCEPT:
            return Condition('good', 'accepted by the host')
        if result['ruling'] == Ruling.REFUSE:
            return Condition('bad', 'refused by the host')
        if result['cause'] != Cause.SOLVED:
            return Condition('bad', CAUSES.get(result['cause'], 'DNF'))
        if result['verdict'] == Judgment.VERIFIED:
            return Condition('good', 'verified')

        return Condition(
            'caution' if result['verdict'] == Judgment.SUSPECT else 'bad',
            f'{ result["verdict"] }: { BattleBoard.spell_reasons(result) }',
        )

    @staticmethod
    def spell_reasons(result: dict[str, Any]) -> str:
        """
        Say what the checks saw in a result.

        Args:
            result: The result.

        Returns:
            The reasons, one of a newer arena being told as it is.

        """
        return ', '.join(
            REASONS.get(reason, reason.replace('_', ' '))
            for reason in result['reasons']
        )

    def doubt_view(self, doubt: dict[str, Any]) -> Doubt:
        """
        Show a result to judge.

        Args:
            doubt: The result.

        Returns:
            What the host has to know of it.

        """
        reason = self.score_condition(doubt).text
        if doubt['cause'] != Cause.SOLVED and doubt['reasons']:
            reason = f'{ reason }, { self.spell_reasons(doubt) }'

        return Doubt(
            f'Match { doubt["number"] }', self.name(doubt['player']),
            doubt['time'], reason,
            ranked=(
                doubt['cause'] == Cause.SOLVED
                and doubt['verdict'] == Judgment.SUSPECT
            ),
        )

    def spell_ruling(self, data: dict[str, Any]) -> str:
        """
        Say what the host made of a result.

        Args:
            data: The ruling.

        Returns:
            The sentence, empty for a result nothing is known of.

        """
        doubt = self.doubts.get((data['match'], data['player']))
        if doubt is None:
            return ''

        verb = (
            'accepted' if data['ruling'] == Ruling.ACCEPT else 'refused'
        )

        return (
            f'The host { verb } the { format_duration(doubt["time"]) } of '
            f'{ self.name(data["player"]) } in match { doubt["number"] }.'
        )

    def standings(
            self, lines: Iterable[dict[str, Any]],
    ) -> tuple[Standing, ...]:
        """
        Read where a battle stands.

        Args:
            lines: The players, as they are told.

        Returns:
            The players, the first one first.

        """
        return tuple(
            Standing(
                self.who(line['player']), line['rank'], line['average'],
                line['best'], line['wins'], tuple(line['times']),
            )
            for line in lines
        )

    def match_view(self, end: dict[str, Any]) -> MatchView:
        """
        Sum up a match.

        Args:
            end: What the arena tells of its end.

        Returns:
            The match.

        """
        ranking = end['ranking']
        times = {
            player: self.results[player]['time'] for player in ranking
        }
        first = min(times.values(), default=0)
        ranks = {
            player: 1 + sum(other < time for other in times.values())
            for player, time in times.items()
        }
        others = [player for player in self.results if player not in times]

        return MatchView(
            self.title,
            self.verdict(
                times.get(self.player, 0),
                [
                    time for player, time in times.items()
                    if player != self.player
                ],
                self.player in self.results,
            ),
            tuple(
                Score(
                    self.who(player), ranks.get(player, 0),
                    self.results[player]['time'] if player in times
                    or self.results[player]['cause'] == Cause.SOLVED else 0,
                    times.get(player, first) - first,
                    self.score_condition(self.results[player]),
                )
                for player in (*ranking, *others)
            ),
            self.standings(end['standings']),
            self.rule,
        )

    def battle_view(self, result: dict[str, Any]) -> BattleView:
        """
        Sum up a battle.

        Args:
            result: What the arena tells of its end.

        Returns:
            The battle.

        """
        lines = result['standings']
        worth = {line['player']: line['average'] or 0 for line in lines}
        played = max((len(line['times']) for line in lines), default=0)
        own = worth.pop(self.player, None)
        rank = next((
            line['rank'] for line in lines if line['player'] == self.player
        ), 0)
        verdict = self.verdict(
            own or 0, [time for time in worth.values() if time],
            own is not None,
        )
        winners = [line for line in lines if line['rank'] == 1]
        # A best time decides where no average does
        rule = (
            self.spell_rule(played)
            if any(line['average'] for line in winners) else 'time'
        )
        if verdict.margin:
            name = rule if rule.startswith('Ao') else 'average'
            verdict = verdict._replace(margin=f'{ verdict.margin } on { name }')
        elif rank == 1 and any(any(line['times']) for line in lines):
            verdict = Verdict('WIN', '', 'good')

        return BattleView(
            f'Battle { self.room["room"] }',
            verdict,
            self.standings(lines),
            trimmed=(
                self.room['rules']['matches'] >= TRIMMED_MATCHES
                and played > TRIMMED_RESULTS
            ),
            rule=rule,
            winners=tuple(
                self.name(line['player']) for line in winners if line['best']
            ),
            abandoned=result['reason'] == BattleEnd.ABANDONED,
        )

    @staticmethod
    def verdict(own: int, others: list[int], played: bool) -> Verdict:  # ruff: ignore[boolean-annotated-positional-parameter]
        """
        Tell whether the player won.

        Args:
            own: Their time, 0 for a DNF.
            others: Times of the others, the DNF being left out.
            played: Whether they were part of it.

        Returns:
            What came out of it. A tie is a win.

        """
        if not played:
            return Verdict()
        if not own:
            return Verdict('DNF', '', 'bad')
        if not others:
            return Verdict('WIN', '', 'good')

        margin = own - min(others)
        text = f'by { format_duration(abs(margin)) }'

        return (
            Verdict('LOSS', text, 'bad') if margin > 0
            else Verdict('WIN', text, 'good')
        )
