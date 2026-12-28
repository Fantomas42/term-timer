"""
The terminal client of a battle, for its host and for its guests.

It is a solving session whose attempts are the matches of a room, each
solve being given to the daemon of the player once its match is over. The
arena decides of everything but one thing: the GO is announced ahead, on
the clock of this machine, and shown without waiting for the network.

A connection lost is opened again as long as the seat is kept. Coming
back, or taking a seat back in another process, is coming in: the answer
of the arena says all there is to know.
"""
import asyncio
import logging
import math
import time
from argparse import Namespace
from contextlib import suppress
from dataclasses import dataclass
from dataclasses import field
from functools import partial
from typing import TYPE_CHECKING
from typing import Any
from typing import Final
from typing import override

from term_timer.client.arena import ArenaClient
from term_timer.client.arena import ArenaEndedError
from term_timer.client.arena import ArenaUnreachableError
from term_timer.client.arena_launcher import LOCALHOST
from term_timer.client.arena_launcher import ArenaLauncher
from term_timer.client.board import BattleBoard
from term_timer.client.connection import GoneError
from term_timer.client.footer import Footer
from term_timer.client.keeper import SolveKeeper
from term_timer.client.keyboard import Key as Typed
from term_timer.client.launcher import LaunchError
from term_timer.client.request import attempt_request
from term_timer.client.screen import SolveScreen
from term_timer.client.solve import NAME
from term_timer.client.solve import QUIT_KEYS
from term_timer.client.solve import SolveClient
from term_timer.config import DEBUG
from term_timer.constants import ESCAPE_CHAR
from term_timer.constants import SECOND
from term_timer.engine.match import Ruling
from term_timer.engine.room import COUNTDOWN_TOPIC
from term_timer.engine.room import MATCH_END_TOPIC
from term_timer.engine.room import MATCH_RESULT_TOPIC
from term_timer.engine.room import MATCH_RULING_TOPIC
from term_timer.engine.room import MATCH_START_TOPIC
from term_timer.engine.room import MATCH_STATE_TOPIC
from term_timer.engine.room import ROOM_RESULT_TOPIC
from term_timer.engine.room import ROOM_STATE_TOPIC
from term_timer.engine.room import SEAT_DELAY
from term_timer.engine.room import MatchPhase
from term_timer.engine.room import RoomPhase
from term_timer.interface.design.bricks.keys import Key
from term_timer.interface.design.bricks.message import MessageKind
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.battle import Waiting
from term_timer.interface.screens.battle import draw_battle
from term_timer.interface.screens.battle import draw_choice
from term_timer.interface.screens.battle import draw_doubt
from term_timer.interface.screens.battle import draw_go
from term_timer.interface.screens.battle import draw_invitation
from term_timer.interface.screens.battle import draw_lobby
from term_timer.interface.screens.battle import draw_match
from term_timer.interface.screens.battle import draw_pause
from term_timer.interface.screens.battle import draw_under
from term_timer.interface.screens.battle import draw_waiting
from term_timer.interface.screens.battle import plain_battle
from term_timer.interface.screens.battle import plain_invitation
from term_timer.interface.screens.battle import plain_match
from term_timer.interface.screens.notice import notice
from term_timer.interface.sounds import SOUND_PLAYER
from term_timer.logger import spawn
from term_timer.protocol.frames import GYRO_TOPIC
from term_timer.protocol.frames import HISTORY_TOPIC
from term_timer.protocol.frames import MOVE_TOPIC
from term_timer.protocol.frames import ROTATION_TOPIC
from term_timer.protocol.frames import CloseCode
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.identity import Identity
from term_timer.protocol.invitation import PRINT_LENGTH
from term_timer.protocol.invitation import USUAL_PORT
from term_timer.protocol.invitation import Invitation

if TYPE_CHECKING:
    from collections.abc import Callable

    from cubing_algs.vcube import VCube
    from rich.text import Text

    from term_timer.client.cube import Sender
    from term_timer.interface.design.theme import TerminalTheme
    from term_timer.interface.screens.battle import Rival
    from term_timer.interface.screens.training import CaseView

logger = logging.getLogger(__name__)

REMOVE_KEY: Final = 'k'
HOLD_KEY: Final = 'n'
STOP_KEY: Final = 'x'

# What the host makes of a doubtful result
RULING_KEYS: Final = {'a': Ruling.ACCEPT, 'r': Ruling.REFUSE}

LEAVE: Final = Key('q', 'Leave')
REMOVE: Final = Key(REMOVE_KEY, 'Remove a player')
JUDGE: Final = (Key('a', 'Accept'), Key('r', 'Refuse'))

# Keys choosing a player, one each
CHOICES: Final = '123456789'

# Seconds between two looks at the time left, for it to be told on time
PULSE: Final = 0.25

# What the solve of a player is made of
TURNS: Final = frozenset({MOVE_TOPIC, HISTORY_TOPIC, ROTATION_TOPIC})

# What tells a cube, and its owner, from any other: never given to others
SECRETS: Final = frozenset({'mac_address', 'serial'})

# Why the connection closed: what is said, and the exit code
FAREWELLS: Final[dict[int | None, tuple[str, MessageKind, int]]] = {
    CloseCode.REMOVED: ('The host removed you from { room }.', 'caution', 0),
    CloseCode.REPLACED: (
        'You joined { room } from another terminal.', 'caution', 0,
    ),
    CloseCode.STOPPING: ('The arena closed.', 'none', 0),
}

LOST: Final[tuple[str, MessageKind, int]] = (
    'The arena is gone.', 'bad', 1,
)

SILENT: Final[tuple[str, MessageKind, int]] = (
    'The arena does not answer any more.', 'bad', 1,
)

GIVEN_UP: Final[tuple[str, MessageKind, int]] = (
    'Your seat was given up, the battle goes on without you.', 'bad', 1,
)

# Seconds a client tries to come back: past it, its seat is given up
RETURN_DELAY: Final = SEAT_DELAY / SECOND

# Seconds left to the daemon to write the last solves, once out of the room
KEEPING_DELAY: Final = 5.0

# Seconds before each try: a network needs some to be there again
RETURN_PERIOD: Final = 1.0


def count_solves(count: int) -> str:
    """
    Tell how many solves there are.

    Args:
        count: How many.

    Returns:
        The words.

    """
    return f'{ count } solve{ "s" if count > 1 else "" }'


@dataclass
class Hosting:
    """
    What a host asks for, besides playing.

    Attributes:
        launcher: What starts the arena.
        rules: Rules of the battles.
        bots: Seconds each bot takes to solve.

    """

    launcher: ArenaLauncher
    rules: dict[str, Any] = field(default_factory=dict)
    bots: list[float] = field(default_factory=list)


class BattleScreen(SolveScreen):
    """The screen of a solve, the other players under it."""

    sequel = ('Cube scrambled.', 'Do not turn before the GO.')

    def __init__(self, options: Namespace, footer: Footer) -> None:
        """
        Prepare the screen.

        Args:
            options: The command line, for what it shows.
            footer: The keys and the status bar to pin at the bottom.

        """
        super().__init__(options, footer)

        self.title = ''
        # Whether the scramble shown is the way back to one left too soon
        self.returning = False
        # What draws the others, for as long as they are worth it
        self.others: (
            Callable[[TerminalTheme, int], list[Text]] | None
        ) = None
        # What is shown while nothing runs by itself
        self.board: (
            Callable[[TerminalTheme, int], list[Text]] | None
        ) = None

    @property
    @override
    def attempt(self) -> str:
        """What the match is called."""
        return self.title

    @property
    @override
    def advice(self) -> str:
        """What to do in front of the scramble."""
        if self.returning:
            return 'Turn back to the scramble'

        return 'Apply the scramble'

    @override
    async def wipe(self) -> None:
        """Clear what lives, the board included."""
        self.board = None
        await super().wipe()

    def show_board(
            self, draw: 'Callable[[TerminalTheme, int], list[Text]]',
    ) -> None:
        """
        Show something nothing moves but the arena.

        Args:
            draw: What draws it.

        """
        self.board = draw
        SCREEN.live(draw)

    def show_others(self) -> None:
        """Draw the others again, under the scramble or the time."""
        if self.applying:
            SCREEN.live(self.draw_scramble)
        else:
            # Left to the next frame of the stopwatch
            self.shown_style = ''

    @override
    def start_line(
            self, cube: 'VCube', case: 'CaseView | None' = None,
    ) -> None:
        """
        Display the scramble to apply, or the way back to it.

        The cube is held as the solver wants it by then: neither its
        picture nor the rotation before the scramble is of any use.

        Args:
            cube: The cube once scrambled.
            case: The case it leads to, None in a battle.

        """
        wanted, self.show_cube = (
            self.show_cube, self.show_cube and not self.returning,
        )
        try:
            super().start_line(cube, case)
        finally:
            self.show_cube = wanted

        if self.returning and self.applying:
            self.applying = self.applying._replace(rotation='')
            SCREEN.live(self.draw_scramble)

    @override
    def draw_under(self, theme: 'TerminalTheme', width: int) -> 'list[Text]':
        """
        Draw the others under a scramble.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines.

        """
        return self.others(theme, width) if self.others else []

    @override
    def draw_attempt(
            self, theme: 'TerminalTheme', width: int,
    ) -> 'list[Text]':
        """
        Draw the attempt as it stands, the others under it.

        They leave a window too low for both: the steps and the time are
        what a solver looks at.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines.

        """
        lines = super().draw_attempt(theme, width)
        under = self.draw_under(theme, width)
        if SCREEN.region and len(lines) + len(under) > SCREEN.region.room:
            return lines

        return [*lines, *under]

    @override
    def draw_countdown(
            self,
            left: float,
            length: float,
            clock: str,
            theme: 'TerminalTheme',
            width: int,
    ) -> 'list[Text]':
        """
        Draw the countdown to the GO.

        Args:
            left: Seconds left.
            length: Seconds it lasts.
            clock: What is left, as it is written.
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines.

        """
        return draw_go(left, length, clock, theme, width)


class BattleClient(SolveClient):  # ruff: ignore[too-many-public-methods]
    """
    A battle, seen from the terminal of one of its players.

    Nothing is decided here, nor written. The arena decides of the battle,
    and the daemon of this machine only gets the solves of its player.
    """

    screen: BattleScreen

    def __init__(
            self,
            options: Namespace,
            identity: Identity,
            invitation: Invitation | None = None,
            hosting: Hosting | None = None,
    ) -> None:
        """
        Prepare a player, nothing being started yet.

        Args:
            options: The command line, complete as the one of a solve.
            identity: Who plays.
            invitation: The room to join, None to open one.
            hosting: What the host asks for, None for a guest.

        """
        super().__init__(options, attempt_request(options, 0))

        self.identity = identity
        self.invitation = invitation
        self.hosting = hosting
        self.board = BattleBoard(identity.public.player)

        # The players the host chooses from, by their keys
        self.choices: list[str] = []
        # Date of the GO the time runs from, 0 when it does not
        self.running = 0
        # What the inspection put off still lasts, None when it is not
        self.held: float | None = None
        self.pulse: asyncio.Task[None] | None = None

        # Date the seat is given up at, None as long as the arena is there
        self.away: float | None = None
        self.returning: asyncio.Task[None] | None = None
        # The last ranking shown, of a match or of the battle
        self.summed: dict[str, Any] = {}

        self.keeper = SolveKeeper()
        self.keeping: asyncio.Task[None] | None = None
        # The last match whose solve was kept, or had none
        self.kept = ''
        # Date of the last GO announced, and what the cube did since
        self.start = 0
        self.trace: list[dict[str, Any]] = []
        # Whether the player came in from somewhere else
        self.replaced = False

        self.handlers = {
            'session.scramble': self.on_scramble,
            'session.progress': self.on_progress,
            'session.step': self.on_step,
            'session.state': self.on_state,
            COUNTDOWN_TOPIC: self.on_countdown,
            ROOM_STATE_TOPIC: self.on_room,
            MATCH_START_TOPIC: self.on_match,
            MATCH_STATE_TOPIC: self.on_room,
            MATCH_RESULT_TOPIC: self.on_match_result,
            MATCH_END_TOPIC: self.on_match_end,
            MATCH_RULING_TOPIC: self.on_ruling,
            ROOM_RESULT_TOPIC: self.on_battle_end,
        }

    @override
    def build_footer(self) -> Footer:
        """
        Prepare the keys and the status bar of the battle.

        Returns:
            The footer.

        """
        return Footer('battle', self.options)

    @override
    def build_screen(self) -> BattleScreen:
        """
        Prepare what draws the battle.

        Returns:
            The screen.

        """
        return BattleScreen(self.options, self.footer)

    # The bottom of the screen

    @property
    @override
    def title(self) -> str:
        """Code of the room."""
        return self.invitation.room if self.invitation else ''

    @property
    @override
    def progress(self) -> str:
        """Rank of the match in the battle."""
        return self.board.count

    @property
    @override
    def asking_cube(self) -> bool:
        """Tell whether a cube is looked for, nobody playing without one."""
        return self.waiting and not self.solving

    @property
    def solving(self) -> bool:
        """Tell whether the time runs, a hair before the arena says so."""
        return self.state == 'solving' or bool(self.running)

    @override
    def offer_keys(self) -> None:
        """Offer the keys taken where the battle stands."""
        self.footer.offer(
            self.keys if self.away is None else (LEAVE,),
            cubed=self.away is None,
            asking=bool(self.choices) or self.asking_cube
            or self.board.is_waiting,
        )

    @property
    def expecting(self) -> bool:
        """Whether bots are still on their way to the room."""
        return self.board.is_waiting and self.board.expects_bots(
            time.perf_counter_ns(),
        )

    @property
    def keys(self) -> tuple[Key, ...]:
        """What each key does where the battle stands."""
        removing = (REMOVE,) if self.can_remove else ()
        judging = self.judging_keys
        if self.choices:
            last = min(len(self.choices), len(CHOICES))
            return (
                Key('1' if last == 1 else f'1-{ last }', 'Remove'),
                Key('esc', 'Cancel'),
            )
        if self.solving:
            return (Key(STOP_KEY, 'Stop, the cube is solved'),)
        if self.asking_cube:
            return (
                *judging, Key('any key', 'Look for the cube'), *removing,
                LEAVE,
            )
        if self.board.is_waiting:
            label = 'Not ready' if self.board.is_ready else 'Ready'
            ready = () if self.expecting else (Key('any key', label),)
            return (*judging, *ready, *removing, LEAVE)
        if self.board.is_paused:
            label = (
                'Hold the next match' if self.board.is_ready
                else 'Go on with the next match'
            )
            return (*judging, Key(HOLD_KEY, label), *removing, LEAVE)

        return (LEAVE,)

    @property
    def judging_keys(self) -> tuple[Key, ...]:
        """The keys deciding of a doubtful result, when one is asked."""
        return JUDGE if self.can_judge else ()

    @property
    def can_remove(self) -> bool:
        """Tell whether the host may remove someone where it stands."""
        return (
            self.board.is_host and bool(self.removable)
            and (self.board.is_waiting or (
                self.board.is_paused and bool(self.board.stand['waiting'])
            ))
        )

    @property
    def can_judge(self) -> bool:
        """Tell whether the host is asked about a result where it stands."""
        return (
            self.board.is_host and bool(self.board.pending)
            and not self.choices
            and (self.board.is_waiting or self.board.is_paused)
        )

    @property
    def removable(self) -> list[str]:
        """Those the host may remove, as many as there are keys."""
        return [
            line['player'] for line in self.board.guests
        ][:len(CHOICES)]

    # From the first word to the last

    @override
    async def reach(self) -> None:
        """
        Find the arena, started here for a host.

        Raises:
            LaunchError: There is neither a room to open nor to join.

        """
        token = ''
        target = self.invitation
        if self.hosting is not None:
            door = await self.hosting.launcher.start()
            token = door.token
            target = Invitation(LOCALHOST, door.port, '', door.fingerprint)
        if target is None:
            msg = 'No room to join'
            raise LaunchError(msg)

        await self.open_connection(target, token)

        if self.daemon.outdated:
            self.screen.say(
                'The arena runs another version of term-timer.', 'caution',
            )

    async def open_connection(
            self, target: Invitation, token: str = '',
    ) -> None:
        """
        Connect to the arena, no former connection being of any use.

        Args:
            target: Where it is.
            token: The one it gave to who started it.

        """
        self.daemon = ArenaClient(
            NAME, target, self.identity, player=self.options.name, token=token,
        )
        await self.daemon.open()

    @override
    async def enter(self) -> None:
        """
        Open the room, or come in.

        Raises:
            LaunchError: The arena left meanwhile.

        """
        try:
            await self.come_in()
        except GoneError as error:
            msg = 'The arena left without a word.'
            raise LaunchError(msg) from error

    @property
    def entry(self) -> dict[str, Any]:
        """What one comes in the room with."""
        return {'options': {
            'method': self.request['method'],
            'orientation': self.request['orientation'],
        }}

    async def come_in(self) -> None:
        """Open the room the first time, join it any other."""
        if self.invitation is None and self.hosting is not None:
            entered = await self.daemon.request(
                'room.open', rules=self.hosting.rules, **self.entry,
            )
            self.invitation = Invitation.read(entered['invitation'])
        else:
            entered = await self.daemon.request(
                'room.join', room=self.title, **self.entry,
            )

        # The arena only tells again the results of the last match. With the
        # same seat it is the same battle: none begins without its player
        doubts = (
            {**self.board.doubts} if self.sid and entered['sid'] == self.sid
            else {}
        )
        # Who only watches has none
        self.sid = entered['sid'] or ''
        self.snapshot = entered['snapshot']
        self.board.read(
            self.snapshot, entered['sessions'], entered.get('results', ()),
            entered.get('steps', ()),
        )
        self.board.doubts = doubts | self.board.doubts
        self.state = self.board.states.get(self.sid, 'init')
        self.accepts = {}
        self.screen.inspection_length = self.board.room['rules']['countdown']
        self.footer.tell(daemon='outdated' if self.daemon.outdated else '')

    @override
    def announce(self) -> bool:
        """
        Tell the host what to share, and start the bots.

        Returns:
            True: there is always a room to be in.

        """
        super().announce()
        if self.hosting is None or self.invitation is None:
            # A battle under way only takes back who has a seat in it
            self.screen.say(
                f'You are in room { self.title }.' if self.board.is_waiting
                else f'You took your seat in { self.title } back.', 'good',
            )
            return True

        shared = (
            self.invitation.link,
            self.invitation.fingerprint[:PRINT_LENGTH], self.title,
        )
        self.screen.write_lines(
            partial(draw_invitation, *shared),
            partial(plain_invitation, *shared),
        )
        if self.invitation.port != USUAL_PORT:
            self.screen.say(
                f'Port { USUAL_PORT } is taken, this room is on '
                f'{ self.invitation.port }: a firewall may stop the others.',
                'caution',
            )
        self.board.invite_bots(
            len(self.hosting.bots), time.perf_counter_ns(),
        )
        self.hosting.launcher.invite(self.invitation, self.hosting.bots)

        return True

    @override
    async def connect_cube(self) -> None:
        """Look for the cube, asked for again as long as it is missing."""
        self.waiting = not await self.look_for_cube(fallback='')

    @override
    async def arrive(self) -> None:
        """Bring the cube to the room, then show where it stands."""
        # Before anything may fail: what is left to come back is told too
        if self.pulse is None:
            self.pulse = spawn(self.beat(), 'battle-pulse')
        await self.recover()
        if self.cube.connected:
            await self.attach()

        self.hear()
        self.show()
        self.screen.spell_keys()
        self.asked = time.perf_counter_ns()

    async def recover(self) -> None:
        """Name the match under way, and show the last ranking missed."""
        self.screen.title = self.board.title
        self.keep(self.snapshot.get(MATCH_END_TOPIC, {}))

        missed = self.snapshot.get(ROOM_RESULT_TOPIC)
        show = self.on_battle_end
        if missed is None:
            missed = self.snapshot.get(MATCH_END_TOPIC)
            show = self.on_match_end

        if missed and missed != self.summed and self.concerns(missed):
            await show(missed)

    def concerns(self, end: dict[str, Any]) -> bool:
        """
        Tell whether a ranking missed is worth being shown.

        Args:
            end: What the arena tells of it.

        Returns:
            True when the player is in there.

        """
        return any(
            line['player'] == self.board.player for line in end['standings']
        )

    def keep(self, end: dict[str, Any]) -> None:
        """
        Give the solve of a match to the daemon, the battle going on.

        Args:
            end: What the arena tells of its end, once or more.

        """
        name = end.get('match', '')
        if self.options.free_play or name == self.kept:
            return

        self.kept = name
        solve = self.board.own_solve(end)
        if solve is not None:
            self.keeper.add({'date': int(time.time()), **solve})
            self.keeping = spawn(self.write_down(), 'battle-keeping')

    def keep_own(self) -> None:
        """
        Keep a solve whose match is not over, the arena being gone before.

        It only tells the moves at the end of the match, which another one
        may follow before the return: they are the ones the cube told here.
        """
        result = self.board.results.get(self.board.player)
        if result is None:
            return

        self.keep({'match': result['match'], 'solves': [{
            'player': self.board.player,
            'moves': [
                turn for turn in self.trace
                if self.start <= turn['clock'] <= self.start + result['time']
            ],
        }]})

    async def write_down(self) -> None:
        """Have the solves written, and say what prevents it."""
        problem = await self.keeper.flush()
        if problem:
            self.put(partial(self.on_not_written, problem))

    async def on_not_written(self, problem: str) -> None:
        """
        Tell that a solve waits for the daemon.

        Args:
            problem: What prevents it from being written.

        """
        self.screen.say(f'Your solve is not saved yet: { problem }', 'caution')
        self.show()

    async def keep_last(self) -> None:
        """Try the solves left a last time, and say what became of them."""
        problem = ''
        try:
            async with asyncio.timeout(KEEPING_DELAY):
                problem = await self.keeper.flush()
        except TimeoutError:
            problem = 'the daemon does not answer'

        with suppress(OSError):
            if self.keeper.written:
                self.screen.say(
                    f'{ count_solves(self.keeper.written) } saved in '
                    'solves/battle.', 'good',
                )
            if self.keeper.solves:
                # There is a log in debug mode only
                if DEBUG:
                    self.keeper.log_lost()
                self.screen.say(
                    f'{ count_solves(len(self.keeper.solves)) } may be lost'
                    f'{ ", see the log" if DEBUG else "" }: { problem }',
                    'bad',
                )

    @override
    async def take_leave(self) -> None:
        """Give the seat up, the others going on at once."""
        self.cube.send = None
        for task in (self.pulse, self.returning):
            if task is not None:
                task.cancel()
        if self.sid and self.reason in {'', 'left'}:
            await self.daemon.request('room.leave')

    @override
    async def leave(self) -> None:
        """Leave the battle, and stop an arena nobody else is in."""
        try:
            await super().leave()
        finally:
            if self.hosting is not None and not (
                    self.board.humans or self.replaced
            ):
                await self.hosting.launcher.stop()
            await self.keep_last()

    @override
    async def summarize(self) -> None:
        """Clear the screen: each battle was summed up as it ended."""
        await self.screen.wipe()

    @override
    async def on_gone(self) -> None:
        """Come back, unless the arena said why it closed the connection."""
        if self.reason:
            return

        code = self.daemon.opened.close_code
        logger.info('The connection to the arena closed: %s', code)
        self.cube.send = None
        if self.leaving:
            self.reason = 'gone'
            return
        self.replaced = code == CloseCode.REPLACED
        if code in FAREWELLS:
            await self.part(*FAREWELLS[code])
            return

        self.keep_own()
        # What was on the screen is over: the GO announced, the time
        self.state = ''
        self.accepts = {}
        self.running = 0
        self.inspections += 1
        self.held = None
        self.choices = []

        await self.screen.wipe()
        self.screen.say('The connection is lost.', 'bad')
        self.footer.tell(daemon='gone')
        self.away = time.monotonic() + RETURN_DELAY
        self.look_for_arena()
        self.show()

    def look_for_arena(self) -> None:
        """Look for the arena, the keys being read meanwhile."""
        self.returning = spawn(self.reopen(), 'battle-return')

    async def reopen(self) -> None:
        """Connect again, as long as the seat is kept."""
        target = self.invitation
        if target is None or self.away is None:
            return
        if self.hosting is not None:
            target = target._replace(address=LOCALHOST)

        while (left := self.away - time.monotonic()) > 0:
            await asyncio.sleep(min(RETURN_PERIOD, left))
            try:
                await self.open_connection(target)
            except ArenaEndedError as error:
                logger.info('No arena any more: %s', error)
                self.put(partial(self.part, *LOST))
                return
            except ArenaUnreachableError as error:
                logger.info('Not back yet: %s', error)
            else:
                self.put(self.on_reopened)
                return

        self.put(partial(self.part, *SILENT))

    async def on_reopened(self) -> None:
        """Take the seat back, the arena being there again."""
        former = self.sid
        try:
            await self.come_in()
            self.away = None
            await self.welcome_back(renewed=self.sid != former)
            await self.arrive()
        except GoneError:
            logger.info('Gone again before being back')
            if self.away is None:
                await self.on_gone()
            else:
                self.look_for_arena()
        except ProtocolError as error:
            logger.warning('Not taken back: %s %s', error.code, error)
            await self.part(
                *(GIVEN_UP if error.state == RoomPhase.RUNNING else LOST),
            )

    async def welcome_back(self, *, renewed: bool) -> None:
        """
        Say that the player is back.

        Args:
            renewed: Whether they had to take another seat.

        """
        await self.screen.wipe()
        self.screen.say(f'You are back in { self.title }.', 'good')
        if renewed:
            self.screen.say(
                'Your seat was given up: you are a new player.', 'caution',
            )

    async def part(
            self, sentence: str, kind: MessageKind, code: int,
    ) -> None:
        """
        End the battle here, telling why.

        Args:
            sentence: What happened.
            kind: What its light tells.
            code: The exit code of the command.

        """
        self.reason = 'gone'
        self.code = code
        self.footer.offer(cubed=False)
        await self.screen.wipe()
        self.screen.say(sentence.replace('{ room }', self.title), kind)

    # The cube

    @property
    @override
    def sender(self) -> 'Sender':
        """What takes the moves, and little else."""
        return self.confide

    @property
    @override
    def device(self) -> dict[str, Any]:
        """The name of the cube alone."""
        return {'name': self.cube.device['name']}

    async def confide(self, topic: str, **data: Any) -> None:  # ruff: ignore[any-type]
        """
        Tell the arena what it may know of the cube.

        Args:
            topic: What it is.
            data: What there is to say of it.

        """
        if topic in TURNS:
            self.trace.append({'move': data['move'], 'clock': data['clock']})
        # Told to nobody by an arena, and there are dozens a second
        if topic != GYRO_TOPIC:
            await self.daemon.send(topic, **{
                name: value for name, value in data.items()
                if topic != 'cube.hardware' or name not in SECRETS
            })

    @override
    async def prompt(self) -> None:
        """Show again where the battle stands."""
        self.show()
        if self.asking_cube:
            self.screen.spell_keys()
        self.asked = time.perf_counter_ns()

    # The keys

    @override
    async def on_key(self, key: Typed) -> None:
        """
        Do what a key means where the battle stands.

        Args:
            key: The key.

        """
        if key.clock < self.asked or self.leaving:
            logger.info('Key %r pressed too early', key.char)
            return

        char = key.char
        if self.choices:
            await self.remove(char)
        elif self.solving:
            if char == STOP_KEY and 'attempt.stop' in self.accepts:
                await self.ask('attempt.stop', clock=key.clock)
        elif char in QUIT_KEYS:
            self.reason = 'left'
        elif self.away is not None:
            logger.info('Key %r pressed without an arena', char)
        elif char in self.host_keys:
            await self.decide(char)
        elif self.asking_cube:
            await self.replace_cube('')
        elif (self.board.is_waiting and not self.expecting) or (
                self.board.is_paused and char == HOLD_KEY
        ):
            await self.ask('room.ready', ready=not self.board.is_ready)

    async def remove(self, char: str) -> None:
        """
        Remove the player chosen by the host, any other key giving up.

        Args:
            char: The key.

        """
        choices, self.choices = self.choices, []
        rank = CHOICES.find(char)
        if char != ESCAPE_CHAR and 0 <= rank < len(choices):
            await self.ask('room.remove', player=choices[rank])
        self.show()

    @property
    def host_keys(self) -> set[str]:
        """The keys only a host has, where it stands."""
        return {
            *((REMOVE_KEY,) if self.can_remove else ()),
            *(RULING_KEYS if self.can_judge else ()),
        }

    async def decide(self, char: str) -> None:
        """
        Do what a key of the host means: choose a player, or judge.

        Args:
            char: The key.

        """
        if char == REMOVE_KEY:
            # Kept as it is: a key never changes of player under a finger
            self.choices = self.removable
            self.show()
            return

        doubt = self.board.pending[0]
        await self.ask(
            'room.judge', match=doubt['match'], player=doubt['player'],
            ruling=RULING_KEYS[char],
        )
        # A key pressed twice is no word on the next one
        self.asked = time.perf_counter_ns()

    @override
    async def ask(self, command: str, **args: Any) -> None:
        """
        Command the arena, a refusal being told.

        Args:
            command: What to do.
            args: How.

        """
        if command.startswith('attempt.'):
            args['sid'] = self.sid
        try:
            await self.daemon.request(command, **args)
        except GoneError:
            logger.info('%s not heard, the arena is gone', command)
        except ProtocolError as error:
            logger.info('%s refused: %s %s', command, error.code, error)
            self.screen.say(f'{ error }.', 'caution')

    # The events

    @override
    def dispatch(self, event: dict[str, Any]) -> None:
        """
        Queue an event: those of the others count too.

        Args:
            event: The event.

        """
        self.put(partial(
            self.on_event, event['topic'], event['sid'], event['data'],
        ))

    async def on_event(
            self, topic: str, sid: str, data: dict[str, Any],
    ) -> None:
        """
        Learn what an event tells, then do what it calls for.

        Args:
            topic: Its topic.
            sid: The session it is about, empty for the room.
            data: What happened.

        """
        self.board.take(topic, sid, data)

        handler = self.handlers.get(topic) if sid in {'', self.sid} else None
        if handler is not None:
            await handler(data)
        else:
            self.show(changed=True)

    async def on_room(self, _data: dict[str, Any]) -> None:
        """Show who is there, and who is waited for."""
        if not self.can_remove:
            self.choices = []
        self.show(changed=True)

    async def on_match(self, _data: dict[str, Any]) -> None:
        """Start a match, whatever was on the screen."""
        self.choices = []
        self.held = None
        await self.screen.wipe()
        self.screen.title = self.board.title
        self.tell_session()
        self.show()

    @override
    async def on_scramble(self, data: dict[str, Any]) -> None:
        """
        Note the scramble, or the way back to it after a false start.

        Args:
            data: The scramble.

        """
        await super().on_scramble(data)

        inspecting = self.state == 'inspecting'
        self.screen.returning = inspecting or self.state == 'scrambled'
        if self.screen.returning:
            await self.screen.wipe()
            SOUND_PLAYER.cube_move_missed()
            self.screen.say(
                'You turned before the GO: it is put off for everyone.'
                if inspecting else
                'You turned: the cube is not scrambled any more.', 'caution',
            )

    @override
    async def on_state(self, data: dict[str, Any]) -> None:
        """
        Show the state the player enters.

        Args:
            data: The state.

        """
        self.state = data['state']
        self.accepts = data['accepts']
        at = self.local_date(data.get('at'))
        self.cube.set_state(self.state, at)

        if self.state == 'solving':
            await self.go(data['at'])
        elif self.state != 'inspecting':
            # The GO announced is not to come any more
            self.inspections += 1
            self.running = 0
        if self.state == 'scrambling':
            await self.show_scramble(cubed=True)
        elif self.state == 'stop':
            await self.screen.stop_stopwatch(at)

        self.show()

    async def on_countdown(self, data: dict[str, Any]) -> None:
        """
        Run the inspection, or suspend it.

        Args:
            data: What it still lasts, and the date of the GO here.

        """
        self.inspections += 1
        at = data['at']

        if at is None:
            self.held = data['seconds']
            if self.state == 'scrambled':
                await self.screen.wipe()
                self.screen.say(self.held_message, 'caution')
                self.show()
            return

        self.held = None
        self.start, self.trace = at, []
        await self.screen.wipe()
        left = max(at - time.perf_counter_ns(), 0) / SECOND
        self.screen.start_inspection(left)
        asyncio.get_running_loop().call_later(
            left, self.put, partial(self.on_go, self.inspections, at),
        )

    @property
    def held_message(self) -> str:
        """Why the GO is put off."""
        late = [
            line for line in self.board.others
            if line['player'] in self.board.stand.get('waiting', [])
        ]
        names = ', '.join(line['name'] for line in late)
        if any(
                self.board.states.get(line['sid']) == 'scrambling'
                for line in late
        ):
            return f'{ names } turned before the GO: it is put off.'

        return f'The GO is put off, waiting for { names or "the others" }.'

    async def on_go(self, number: int, at: int) -> None:
        """
        Show the GO, whatever the network does.

        Args:
            number: The countdown it ends.
            at: Its date.

        """
        if self.state == 'inspecting' and number == self.inspections:
            SOUND_PLAYER.la_4()
            await self.go(at)
            self.show()

    async def go(self, at: int) -> None:
        """
        Run the time from the GO, unless it does already.

        Args:
            at: Date of the GO.

        """
        if self.running == at:
            return

        self.running = at
        self.inspections += 1
        await self.screen.wipe()
        self.screen.others = partial(self.draw_others, solving=True)
        self.screen.start_stopwatch(at)

    async def on_match_result(self, data: dict[str, Any]) -> None:
        """
        Hear what the match is worth for a player.

        Args:
            data: The result.

        """
        if data['player'] == self.board.player:
            if data['flag']:
                SOUND_PLAYER.solve_failed()
            else:
                SOUND_PLAYER.solve_success()

        self.show(changed=True)

    async def on_match_end(self, data: dict[str, Any]) -> None:
        """
        Sum the match up.

        Args:
            data: Its ranking, and where the battle stands.

        """
        self.attempts += 1
        self.keep(data)
        await self.screen.wipe()
        self.show_match(data)
        self.show()

    async def on_ruling(self, data: dict[str, Any]) -> None:
        """
        Say what the host decided, and show the ranking it makes.

        Args:
            data: The ruling.

        """
        sentence = self.board.spell_ruling(data)
        if not sentence:
            return

        if not (self.board.is_waiting or self.board.is_paused):
            # The next match already runs: its end has the ranking
            self.screen.say(sentence)
            return

        await self.screen.wipe()
        self.screen.say(sentence, 'none')
        end = self.board.ends.get(ROOM_RESULT_TOPIC)
        if end is not None:
            self.show_battle(end)
        elif MATCH_END_TOPIC in self.board.ends:
            self.show_match(self.board.ends[MATCH_END_TOPIC])
        self.show()

    def show_match(self, data: dict[str, Any]) -> None:
        """
        Write what a match is worth.

        Args:
            data: Its ranking, and where the battle stands.

        """
        self.summed = data
        view = self.board.match_view(data)
        self.screen.write_lines(
            partial(draw_match, view), partial(plain_match, view),
        )

    def show_battle(self, data: dict[str, Any]) -> None:
        """
        Write what a battle is worth.

        Args:
            data: Its ranking.

        """
        self.summed = data
        view = self.board.battle_view(data)
        self.screen.write_lines(
            partial(draw_battle, view), partial(plain_battle, view),
        )

    async def on_battle_end(self, data: dict[str, Any]) -> None:
        """
        Sum the battle up, and wait for a return match.

        Args:
            data: Its ranking.

        """
        await self.screen.wipe()
        self.show_battle(data)
        # A key meant for the match is no wish to play again
        self.asked = time.perf_counter_ns()

    # What is shown

    async def beat(self) -> None:
        """Look at the time left, again and again."""
        while 42:
            await asyncio.sleep(PULSE)
            self.put(self.on_pulse)

    async def on_pulse(self) -> None:
        """Tell the time left, where some is counted."""
        if self.screen.board is not None or self.screen.applying:
            self.show()

    def show(self, *, changed: bool = False) -> None:
        """
        Show where the battle stands, unless something runs by itself.

        Args:
            changed: Whether the others are to be drawn again under it.

        """
        self.tell_session()
        self.offer_keys()

        board = self.choose_board()
        if board is not None:
            self.screen.show_board(board)
        elif changed or self.screen.applying:
            self.screen.show_others()

    def choose_board(
            self,
    ) -> 'Callable[[TerminalTheme, int], list[Text]] | None':
        """
        Choose what there is to look at.

        Returns:
            What draws it, None when a scramble, an inspection or a time is
            on the screen, or when nothing is to be shown.

        """
        if self.away is not None:
            return self.draw_away
        if self.board.is_waiting:
            return self.draw_room
        if self.board.phase == MatchPhase.OVER:
            return self.draw_pause if self.board.is_paused else None
        if self.state in {'scrambling', 'inspecting', 'solving'} or (
                not self.board.phase
        ):
            return None
        if self.state == 'scrambled' and self.held is not None:
            return self.draw_held

        return self.draw_wait

    @property
    def names(self) -> list[str]:
        """Names of the players the host chooses from."""
        return [self.board.name(player) for player in self.choices]

    def left(self) -> int | None:
        """
        Count the seconds left where the match stands.

        Returns:
            The seconds, on the wall clock of the arena.

        """
        ahead = (
            self.daemon.ahead if isinstance(self.daemon, ArenaClient) else 0
        )

        return self.board.left(time.time() + ahead)

    def spell_left(self, *, solving: bool) -> str:
        """
        Tell the time left, once a first player is done.

        Before that, the limit is only there for a battle to end one day.

        Args:
            solving: Whether they solve, or still scramble.

        Returns:
            The sentence, empty as long as nothing presses.

        """
        rule = 'finish_within' if solving else 'start_within'
        left = self.left()
        if left is None or left > self.board.room['rules'][rule]:
            return ''

        return f'{ left }s left to { "solve" if solving else "scramble" }'

    def rivals(self, *, solving: bool) -> 'tuple[Rival, ...]':
        """
        Tell where the others are.

        Args:
            solving: Whether they solve, or still scramble.

        Returns:
            The others.

        """
        return (
            self.board.solvers() if solving else self.board.scramblers()
        )

    def draw_others(
            self, theme: 'TerminalTheme', width: int, *, solving: bool,
    ) -> 'list[Text]':
        """
        Draw the others under what the player does.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.
            solving: Whether they solve, or still scramble.

        Returns:
            The lines.

        """
        return draw_under(
            self.rivals(solving=solving), theme, width, solving=solving,
            left='' if solving else self.spell_left(solving=False),
        )

    @override
    async def show_scramble(self, *, cubed: bool) -> None:
        """
        Show the scramble to apply, the others under it.

        Args:
            cubed: Whether a cube tells how it goes.

        """
        self.screen.others = partial(self.draw_others, solving=False)
        await super().show_scramble(cubed=cubed)

    @property
    def advice(self) -> str:
        """What to do in the room."""
        if self.asking_cube:
            return 'A battle is played on a cube: any key looks for it.'
        bots = self.board.spell_bots(time.perf_counter_ns())
        if self.expecting:
            return bots
        if self.board.is_ready:
            advice = 'It starts by itself once everyone is ready.'
        elif self.attempts:
            advice = 'Press any key for a return match.'
        else:
            advice = 'Press any key when you are ready.'

        return f'{ bots } { advice }'.strip()

    @property
    def holders(self) -> list[str]:
        """Names of those holding the next match."""
        return [
            *(() if self.board.is_ready else ('You',)), *self.board.holders,
        ]

    def draw_room(self, theme: 'TerminalTheme', width: int) -> 'list[Text]':
        """
        Draw the room, and the question asked to its host.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines.

        """
        return [
            *draw_lobby(self.board.lobby(self.advice), theme, width),
            *self.draw_judging(theme, width),
            *(draw_choice(self.names, theme, width) if self.choices else ()),
        ]

    def draw_judging(
            self, theme: 'TerminalTheme', width: int,
    ) -> 'list[Text]':
        """
        Draw the result the host is asked about.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines, none when nothing is asked.

        """
        if not self.can_judge:
            return []

        return draw_doubt(
            self.board.doubt_view(self.board.pending[0]), theme, width,
        )

    def draw_away(self, theme: 'TerminalTheme', width: int) -> 'list[Text]':
        """
        Draw the arena being looked for.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines.

        """
        left = max(math.ceil((self.away or 0) - time.monotonic()), 0)
        draw, _ = notice(
            'wait', f'Coming back to { self.title }, '
            f'your seat is kept for { left }s',
        )

        return draw(theme, width)

    def draw_pause(self, theme: 'TerminalTheme', width: int) -> 'list[Text]':
        """
        Draw what the next match waits for.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines.

        """
        left = self.left()
        holders = self.holders

        if holders:
            verb = 'hold' if holders[0] == 'You' or holders[1:] else 'holds'
            draw, _ = notice(
                'caution', f'{ ", ".join(holders) } { verb } the next match, '
                f'for { left }s at most.',
            )
        else:
            draw = partial(
                draw_pause, left or 0, self.board.room['rules']['pause'],
            )

        return [
            *draw(theme, width),
            *self.draw_judging(theme, width),
            *(draw_choice(self.names, theme, width) if self.choices else ()),
        ]

    def draw_held(self, theme: 'TerminalTheme', width: int) -> 'list[Text]':
        """
        Draw the inspection put off.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines.

        """
        held = self.held or 0.0
        left = self.left()
        names = ', '.join(self.board.holders) or 'the others'

        return draw_go(
            held, self.screen.inspection_length, f'{ held:05.2f}',
            theme, width,
            held=f'waiting for { names }' + (
                '' if left is None else f', { left }s left'
            ),
        )

    def draw_wait(self, theme: 'TerminalTheme', width: int) -> 'list[Text]':
        """
        Draw the others, the player having nothing left to do.

        Args:
            theme: The theme to take the colours from.
            width: Columns available.

        Returns:
            The lines.

        """
        solving = self.board.phase == MatchPhase.SOLVING

        return draw_waiting(
            Waiting(
                self.waited, self.rivals(solving=solving), solving,
                self.spell_left(solving=solving),
            ), theme, width,
        )

    @property
    def waited(self) -> str:
        """What the player did, or who they wait for."""
        if self.board.player in self.board.results:
            return self.board.arrival
        if self.state == 'scrambled':
            names = ', '.join(self.board.holders) or 'the others'
            return f'Waiting for { names }'

        return 'Your cube is missing' if self.waiting else 'Waiting'

    @override
    async def replace_cube(self, char: str) -> None:
        """
        Look for the missing cube, again and again if need be.

        Args:
            char: The key asking for it, nothing being played by hand.

        """
        with suppress(GoneError):
            await super().replace_cube(char)
        await self.prompt()
