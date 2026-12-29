"""
The terminal client of a solving session.

It sees, shows and dates: the daemon decides. Everything that happens
goes through one queue, read by one task, so that nothing is ever drawn
over something else: an event of the daemon, a key, a cube that is gone,
an inspection that is over. Only the moves do not wait for their turn,
they go straight to the daemon.

Arriving, taking a session back and finding the daemon again are one and
the same thing: all that was told is reduced to the last word on each
topic, then drawn once.
"""
import asyncio
import logging
import sys
import time
from argparse import Namespace
from collections.abc import Awaitable
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from typing import Any
from typing import Final

from cubing_algs.constants import DEFAULT_CUBE_SIZE

from term_timer.bluetooth.replay import ReplayPayload
from term_timer.client.connection import DaemonClient
from term_timer.client.connection import DaemonGoneError
from term_timer.client.connection import GoneError
from term_timer.client.connection import ServerClient
from term_timer.client.connection import UnreachableError
from term_timer.client.consultation import stored_solves
from term_timer.client.cube import CubeSource
from term_timer.client.cube import Sender
from term_timer.client.footer import Footer
from term_timer.client.footer import lost_keys
from term_timer.client.footer import session_keys
from term_timer.client.keyboard import Key
from term_timer.client.launcher import DaemonLauncher
from term_timer.client.launcher import LaunchError
from term_timer.client.screen import SolveScreen
from term_timer.client.summary import print_session_summary
from term_timer.client.summary import print_step_summary
from term_timer.client.terminal import HeldTerminal
from term_timer.constants import DNF
from term_timer.constants import ESCAPE_CHAR
from term_timer.constants import HELP_CHAR
from term_timer.constants import SECOND
from term_timer.engine.progress import Status
from term_timer.formatter import format_delta
from term_timer.formatter import format_time
from term_timer.interface.design.bricks.message import MessageKind
from term_timer.interface.sounds import SOUND_PLAYER
from term_timer.logger import spawn
from term_timer.protocol.frames import INFO_TOPIC
from term_timer.protocol.frames import LINK_TOPIC
from term_timer.protocol.frames import RECORD_TOPIC
from term_timer.protocol.frames import SOLVE_TOPIC
from term_timer.protocol.frames import STATS_TOPIC
from term_timer.protocol.frames import STOPPING_TOPIC
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import Kind
from term_timer.protocol.frames import ProtocolError
from term_timer.solve import Solve
from term_timer.wakelock import keep_awake

logger = logging.getLogger(__name__)

NAME: Final = 'term-timer'

QUIT_KEYS: Final = frozenset({'q', ESCAPE_CHAR})

MANUAL_KEY: Final = 'm'

# Verdict of the keys deciding of an attempt, any other one keeping it.
# A verdict the daemon does not offer makes its key any other one.
VERDICT_KEYS: Final[dict[str, str]] = {
    'd': 'dnf',
    '2': 'plus_two',
    'r': 'retry',
    'z': 'discard',
    'k': 'discard',
}

CLOSING_KEYS: Final = QUIT_KEYS | {'k'}

VERDICT_MESSAGES: Final[dict[str, tuple[str, MessageKind]]] = {
    'DNF': ('marked as DNF', 'bad'),
    '+2': ('marked as +2', 'caution'),
}

SAVED: Final[tuple[str, MessageKind]] = ('saved', 'good')

KEPT: Final[tuple[str, MessageKind]] = ('kept', 'good')

# States the session goes through by itself, too short for keys of their own
PASSING_STATES: Final = frozenset({'inspected', 'stop'})

# Reasons of a cancelled attempt that make it one of the attempts asked
# for on the command line
COUNTED_REASONS: Final = frozenset({
    'discarded', 'skipped', 'misfire', 'deleted',
})

LOST_MESSAGES: Final[dict[str, str]] = {
    'source_lost': 'The attempt is cancelled, its cube is gone.',
    'pilot_lost': 'The attempt is cancelled, it was started elsewhere.',
    'deleted': 'This solve was deleted elsewhere.',
}

# What a session taken back was asked, for it to be the same one
ALWAYS_TOLD: Final = frozenset({
    'solves', 'countdown', 'method', 'orientation', 'show_steps',
    'new_cases', 'fsrs',
})

# Daemons started one after the other before giving up
RETURNS: Final = 3

# Seconds left to the daemon to end the session of a client leaving
LEAVE_DELAY: Final = 3.0

# A date further away than this is not on the clock of this machine
CLOCK_REACH: Final = 3600 * SECOND

# Under this age, an inspection starts from its full length
FRESH: Final = SECOND // 10

Step = Callable[[], Awaitable[None]]


class SolveClient:  # ruff: ignore[too-many-public-methods]
    """
    A solving session, seen from a terminal.

    The step of a routine is one too: its cube is the one of the routine,
    found there and left there.
    """

    kind = Kind.SOLVE

    def __init__(
            self,
            options: Namespace,
            request: dict[str, Any],
            replay: ReplayPayload | None = None,
            launcher: DaemonLauncher | None = None,
            cube: CubeSource | None = None,
    ) -> None:
        """
        Prepare a session, nothing being started yet.

        Args:
            options: The command line.
            request: Options of the session, as the daemon takes them.
            replay: What to play instead of a cube.
            launcher: Where the daemon is.
            cube: The cube of the routine this session is a step of.

        """
        self.options = options
        self.request = request
        self.replay = replay
        # Its moves start over: such a session is never taken back
        self.replaying = replay is not None
        self.chained = cube is not None
        self.launcher = launcher or DaemonLauncher()

        self.inbox: asyncio.Queue[Step] = asyncio.Queue()
        self.footer = self.build_footer()
        self.screen = self.build_screen()
        self.cube = cube or self.build_cube()
        self.cube.lost = partial(self.put, self.on_cube_lost)
        self.cube.changed = self.tell_cube
        self.cube.free_play = options.free_play
        self.daemon: ServerClient = DaemonClient(
            NAME, home=self.launcher.home,
        )

        # What the daemon says
        self.sid = ''
        self.info: dict[str, Any] = {}
        self.state = ''
        self.accepts: dict[str, list[str]] = {}
        # Ratings the attempt takes, for a training
        self.ratings: list[int] = []
        self.scramble: dict[str, Any] = {}
        self.stats: dict[str, Any] = {}
        self.records: list[dict[str, Any]] = []
        self.snapshot: dict[str, dict[str, Any]] = {}

        # The attempt stopped and not settled yet
        self.pending: Solve | None = None
        self.pending_saved = False
        self.shown = False

        # What was done here
        self.solves: list[Solve] = []
        self.attempts = 0
        self.scrambles_used = 0
        self.started = time.monotonic_ns()

        # The cube is gone, and waited for
        self.waiting = False
        # A key pressed before the question is not its answer
        self.asked = 0
        self.inspections = 0

        self.taken_back = False
        # Whether some attempts were made by a client before this one
        self.inherited = False
        self.stopping = False
        self.restarting = False
        self.leaving = False
        self.reason = ''
        self.code = 0
        # The connection whose events are queued
        self.heard: ServerClient | None = None

        self.handlers: dict[
            str, Callable[[dict[str, Any]], Awaitable[None]],
        ] = {
            INFO_TOPIC: self.on_info,
            'session.scramble': self.on_scramble,
            'session.progress': self.on_progress,
            'session.step': self.on_step,
            'session.state': self.on_state,
            'session.result': self.on_result,
            RECORD_TOPIC: self.on_record,
            STATS_TOPIC: self.on_stats,
            SOLVE_TOPIC: self.on_solve,
            'session.cancel': self.on_cancel,
            'session.end': self.on_end,
            STOPPING_TOPIC: self.on_stopping,
        }

    def build_footer(self) -> Footer:
        """
        Prepare the keys and the status bar of the session.

        Returns:
            The footer.

        """
        return Footer(self.kind.value, self.options)

    def build_screen(self) -> SolveScreen:
        """
        Prepare what draws the session.

        Returns:
            The screen.

        """
        return SolveScreen(self.options, self.footer)

    def build_cube(self) -> CubeSource:  # ruff: ignore[unused-self]
        """
        Prepare the cube of a session that is no step of a routine.

        Returns:
            The cube, not connected.

        """
        return CubeSource()

    # From the first word to the last

    async def run(self) -> int:
        """
        Run the session, and give the terminal back.

        Returns:
            The exit code of the command.

        Raises:
            CancelledError: On a Ctrl+C, the session being closed.

        """
        if not sys.stdin.isatty():
            self.screen.say('A solving session needs a terminal.', 'bad')
            return 1

        terminal = HeldTerminal()
        try:
            with terminal.held(self.on_typed, self.screen.pinned()):
                return await self.play()
        except asyncio.CancelledError:
            if not terminal.signal:
                raise
            return 128 + terminal.signal

    async def play(self) -> int:
        """
        Run the session in a terminal that is held already.

        Returns:
            The exit code of the command.

        """
        try:
            return await self.live()
        finally:
            # Whatever was interrupted halfway
            with suppress(OSError):
                await self.screen.still()

    async def live(self) -> int:
        """
        Go through the session.

        Returns:
            The exit code of the command.

        """
        try:
            return await self.go_through()
        except (LaunchError, UnreachableError, ProtocolError) as error:
            logger.warning('Session given up: %s', error)
            await self.screen.wipe()
            self.screen.say(str(error), 'bad')
            return 1
        finally:
            await self.leave()

    async def go_through(self) -> int:
        """
        Open the session, follow it to its end and sum it up.

        Returns:
            The exit code of the command.

        """
        self.tell_session()
        # The one of a routine is there already
        self.tell_cube()
        await self.reach()
        await self.enter()
        proceeding = self.announce()
        self.tell_session()
        self.tell_cube()
        if not proceeding:
            return 1

        await self.connect_cube()
        self.started = time.monotonic_ns()
        with keep_awake():
            await self.arrive_or_return()
            await self.follow()
        await self.summarize()

        return self.code

    async def follow(self) -> None:
        """Do what comes in the inbox, until the session is over."""
        while not self.reason:
            step = await self.inbox.get()
            await step()

    def announce(self) -> bool:
        """
        Say what the session is, once open.

        Returns:
            Whether it can go on.

        """
        if self.options.free_play:
            self.screen.say(
                'Free play: solves will not be recorded.', 'caution',
            )

        return True

    def read_info(self) -> None:
        """
        Learn what the daemon said of the session as it opened.

        Raises:
            LaunchError: The daemon left without a word.

        """
        try:
            self.drain()
        except GoneError as error:
            msg = 'The daemon left, see its log.'
            raise LaunchError(msg) from error
        self.info = self.snapshot[INFO_TOPIC]

    # The bottom of the screen

    @property
    def title(self) -> str:
        """What the session is called in the status bar."""
        if self.options.free_play:
            return ''

        return str(
            self.info.get('name') or self.request.get('session') or 'default',
        )

    @property
    def progress(self) -> str:
        """Where the session stands: the attempt out of those asked for."""
        asked = self.request['solves']
        if asked and not self.inherited:
            # The last one is over, and nothing follows it
            return f'{ min(self.attempts + 1, asked) }/{ asked }'

        return f'#{ self.screen.counter }' if self.screen.counter else ''

    def tell_session(self) -> None:
        """Tell the status bar what is under way."""
        self.footer.tell(name=self.title, count=self.progress)

    def tell_cube(self) -> None:
        """Tell the status bar what is known of the cube."""
        there = (
            self.cube.connected and self.options.cube == DEFAULT_CUBE_SIZE
        )
        hold = self.cube.hold if there else ''
        self.footer.tell(
            cube=self.cube.bluetooth_name if there else '',
            cube_lost=self.waiting,
            battery=self.cube.bluetooth_battery if there else None,
            gyroscope=there and bool(self.cube.bluetooth_gyroscope),
            hold=f'{ hold }{ "" if self.cube.tracker.sure else "?" }'
            if hold else '',
            turned=bool(hold) and hold != self.cube.orientation,
        )

    def offer_keys(self) -> None:
        """Offer the keys the session takes where it stands."""
        if self.state in PASSING_STATES:
            return

        self.footer.offer(
            lost_keys(MANUAL_KEY) if self.asking_cube
            else session_keys(
                self.accepts, self.ratings,
                inspected=bool(self.options.countdown),
                unrated=self.unrated,
            ) if self.state
            else (),
            cubed=self.cube.send is not None,
            asking=self.asking_cube or 'attempt.settle' in self.accepts,
        )

    @property
    def unrated(self) -> bool:
        """Tell whether the attempt waits for a rating, as no solve does."""
        return False

    @property
    def asking_cube(self) -> bool:
        """Tell whether the lost cube is waited for."""
        return self.state == 'init' and self.waiting

    async def leave(self) -> None:
        """
        Leave the session, whatever the reason.

        The daemon is told before anything is drawn: the terminal may be
        the very thing that is gone.
        """
        self.leaving = True
        self.footer.offer(cubed=False)

        try:
            async with asyncio.timeout(LEAVE_DELAY):
                await self.take_leave()
        except (TimeoutError, GoneError, ProtocolError) as error:
            logger.warning('The session was not closed: %r', error)
        except OSError as error:
            logger.info('Nothing can be drawn any more: %s', error)

        with suppress(OSError):
            await self.screen.still()
            if self.attempts and not self.chained:
                elapsed = time.monotonic_ns() - self.started
                self.screen.clear_line(full=True)
                self.screen.duration_line(elapsed)
        if self.chained:
            self.cube.send = None
        else:
            with suppress(OSError):
                await self.cube.leave()

        await self.daemon.close()
        if self.daemon.refusals:
            logger.warning('Refused by the daemon: %s', self.daemon.refusals)

    async def take_leave(self) -> None:
        """Close the session, and hear what becomes of it."""
        if self.sid and not self.reason:
            self.hear()
            await self.daemon.request('session.close', sid=self.sid)
            await self.follow()

    # The daemon

    async def reach(self) -> None:
        """Find the daemon, or start it."""
        daemon = DaemonClient(NAME, home=self.launcher.home)
        self.daemon = daemon
        await self.launcher.connect(daemon)

        self.footer.tell(daemon='outdated' if self.daemon.outdated else '')
        if self.daemon.outdated:
            self.screen.say(
                'The daemon runs an older code:', 'caution',
                'term-timer daemon restart',
            )

    async def enter(self) -> None:
        """Take back the session left here, or open one."""
        former = self.sid
        self.taken_back = False
        self.stopping = self.restarting = False

        for session in self.daemon.welcome.get('sessions', []):
            if not self.is_ours(session):
                continue
            try:
                taken = await self.daemon.request(
                    'session.pilot', sid=session['sid'],
                )
            except ProtocolError as error:
                # Taken by another one, or over, in the meantime
                logger.info('Session not taken back: %s', error)
                continue
            self.sid = taken['sid']
            self.snapshot = taken['snapshot']
            self.taken_back = True
            self.inherited = self.inherited or not former
            logger.info('Session %s taken back', self.sid)
            return

        if former:
            self.close_books()

        request = self.remaining
        if request is None:
            self.sid = ''
            self.reason = 'completed'
            return

        self.snapshot = {}
        opened = await self.daemon.request(
            'session.open', kind=self.kind, options=request,
        )
        self.sid = opened['sid']
        logger.info('Session %s opened', self.sid)

    def is_ours(self, session: dict[str, Any]) -> bool:
        """
        Tell whether a session under way is the one to go on with.

        It is the one this client had, or the one left by a client
        killed with the same command line.

        Args:
            session: The session, as told in the welcome.

        Returns:
            True when it can be taken back.

        """
        info = session['snapshot'].get(INFO_TOPIC, {})
        if info.get('pilot') is not None:
            return False
        if self.sid:
            return bool(session['sid'] == self.sid)
        if self.replaying:
            return False

        request = dict(self.request)
        scrambles = request.pop('scrambles', [])
        scramble = session['snapshot'].get('session.scramble', {})

        return bool(
            info.get('kind') == self.kind
            and info.get('cube_size') == request.pop('cube_size')
            and info.get('free_play') == request.pop('free_play')
            and info.get('options') == {
                name: value for name, value in request.items()
                if value or name in ALWAYS_TOLD
            }
            and scramble.get('total', 0) == len(scrambles),
        )

    @property
    def remaining(self) -> dict[str, Any] | None:
        """What is left to ask for, None when all was done."""
        request = dict(self.request)

        if request['solves']:
            request['solves'] -= self.attempts
            if request['solves'] <= 0:
                return None

        if request.get('scrambles'):
            request['scrambles'] = request['scrambles'][self.scrambles_used:]
            if not request['scrambles']:
                return None

        return request

    def close_books(self) -> None:
        """Say what became of the attempt under way in a lost session."""
        solve, self.pending = self.pending, None

        if solve is not None:
            self.attempts += 1
            self.scrambles_used += 1
            if self.pending_saved:
                self.count(solve)
                self.screen.say(
                    'The last solve is saved as it was, '
                    'before your decision.', 'caution',
                )
            else:
                self.screen.say('The last solve could not be saved.', 'bad')
        elif self.state == 'solving':
            self.screen.say('The attempt under way is lost.', 'bad')

        self.state = ''

    def count(self, solve: Solve) -> None:
        """
        Count an attempt nothing can change any more.

        Args:
            solve: The attempt.

        """
        self.solves.append(solve)

    async def arrive(self) -> None:
        """Bring the cube to the session, then draw where it stands."""
        self.drain()

        if self.cube.connected and self.options.cube == DEFAULT_CUBE_SIZE:
            await self.attach()
        elif self.snapshot['session.state']['state'] == 'init':
            if self.waiting or (
                    self.cube.needed
                    and self.options.cube == DEFAULT_CUBE_SIZE
            ):
                # Its loss may not be told yet: going on by hand is not
                # decided here
                logger.info('Still waiting for the cube')
            else:
                await self.daemon.request('source.detach', sid=self.sid)

        self.drain()
        self.hear()
        await self.restore()

    async def arrive_or_return(self) -> None:
        """Arrive, on another daemon if this one is gone already."""
        if self.reason:
            return
        try:
            await self.arrive()
        except GoneError:
            await self.on_gone()

    def drain(self) -> None:
        """
        Reduce what was told so far to the last word on each topic.

        Raises:
            DaemonGoneError: There is nobody to hear any more.

        """
        while not self.daemon.events.empty():
            event = self.daemon.events.get_nowait()
            if event is None:
                msg = 'The daemon left'
                raise DaemonGoneError(msg)

            topic, data = event['topic'], event['data']
            if topic == STOPPING_TOPIC:
                self.stopping = True
                self.restarting = data['restart']
            if topic == 'session.scramble':
                self.snapshot.pop('session.progress', None)
            self.snapshot[topic] = data

    async def restore(self) -> None:
        """Draw the session as it stands."""
        snapshot = self.snapshot
        state = snapshot['session.state']
        self.info = snapshot[INFO_TOPIC]
        self.stats = snapshot[STATS_TOPIC]
        if 'session.scramble' in snapshot:
            await self.on_scramble(snapshot['session.scramble'])
        self.screen.counter = state['counter']

        if self.taken_back:
            self.screen.say('Session taken back where it was.', 'good')

        if 'session.end' in snapshot:
            await self.on_end(snapshot['session.end'])
            return

        if state['state'] == 'saving':
            await self.on_result(snapshot['session.result'])
            await self.show_result()
        else:
            self.pending = None

        if state['state'] == 'scrambled':
            await self.show_scramble(
                cubed=self.info.get('source') is not None,
            )

        await self.on_state(state)

        if state['state'] in {'scrambling', 'scrambled'} and (
                progress := snapshot.get('session.progress')
        ):
            await self.on_progress(progress)

    def hear(self) -> None:
        """Have the events of the daemon queued from here on."""
        if self.heard is not self.daemon:
            self.heard = self.daemon
            spawn(self.listen(self.daemon), 'daemon-events')

    async def listen(self, daemon: ServerClient) -> None:
        """
        Queue what the daemon tells, up to its last word.

        Args:
            daemon: The connection.

        """
        while (event := await daemon.events.get()) is not None:
            self.dispatch(event)

        self.put(self.on_gone)

    def dispatch(self, event: dict[str, Any]) -> None:
        """
        Queue an event for what handles it, if anything does.

        Args:
            event: The event.

        """
        if event['sid'] in {'', self.sid}:
            handler = self.handlers.get(event['topic'])
            if handler is not None:
                self.put(partial(handler, event['data']))

    def put(self, step: Step) -> None:
        """
        Queue something to handle.

        Args:
            step: What handles it.

        """
        self.inbox.put_nowait(step)

    async def ask(self, command: str, **args: Any) -> None:  # ruff: ignore[any-type]
        """
        Command the session.

        A refusal is no accident: the cube stopped the attempt while the
        key was on its way. What changes comes as events anyway.

        Args:
            command: What to do.
            args: How.

        """
        try:
            await self.daemon.request(command, sid=self.sid, **args)
        except GoneError:
            logger.info('%s not heard, the daemon is gone', command)
        except ProtocolError as error:
            logger.info('%s refused: %s %s', command, error.code, error)
            if error.code in {ErrorCode.STORAGE_FAILED, ErrorCode.INTERNAL}:
                await self.screen.wipe()
                self.screen.say(str(error), 'bad')
                await self.prompt()

    async def on_gone(self) -> None:
        """
        Go on without the daemon that left.

        Told to come back, or killed, it is found again or started: the
        session goes on in a new one, unless this one still has it.
        Stopped on purpose, it is not started against the will of whoever
        did it.

        Raises:
            LaunchError: No daemon stays.

        """
        if self.reason:
            return
        if self.leaving:
            self.reason = 'gone'
            return

        self.cube.send = None
        self.footer.tell(daemon='gone')
        self.footer.offer(cubed=False)
        await self.screen.wipe()

        if self.stopping and not self.restarting:
            self.close_books()
            self.screen.say(
                'The daemon was stopped, the session ends with it.', 'bad',
            )
            self.sid = ''
            self.reason = 'stopped'
            self.code = 1
            return

        self.screen.say(
            'The daemon restarts...' if self.restarting
            else 'The daemon is gone, starting it again...', 'caution',
        )

        for _ in range(RETURNS):
            with suppress(GoneError):
                await self.reach()
                await self.enter()
                if not self.reason:
                    await self.arrive()
                return
            await self.daemon.close()

        msg = 'The daemon keeps leaving, see its log.'
        raise LaunchError(msg)

    # The cube

    async def connect_cube(self) -> None:
        """Look for the cube, when the session has one."""
        wanted = self.replay is not None or self.options.bluetooth
        if not wanted or self.options.cube != DEFAULT_CUBE_SIZE:
            return
        if self.cube.sought:
            # By a former step of the routine, found or not
            return

        await self.look_for_cube()

    async def look_for_cube(self, **options: Any) -> bool:  # ruff: ignore[any-type]
        """
        Look for the cube, the observers being told.

        Args:
            options: What changes from the first time.

        Returns:
            Whether it is there.

        """
        # Nobody reads the keys meanwhile
        self.footer.offer(cubed=False)
        await self.tell_link('scanning')
        self.cube.orientation = self.request['orientation']
        found = await self.cube.connect(
            self.options.bluetooth,
            replay=self.replay,
            use_gyroscope=self.options.use_gyroscope,
            **options,
        )
        self.tell_cube()
        if not found:
            await self.tell_link('failed')

        return found

    async def tell_link(self, reason: str) -> None:
        """
        Tell where the search of the cube stands.

        Args:
            reason: How it goes.

        """
        if self.sid:
            with suppress(GoneError):
                await self.daemon.send(
                    LINK_TOPIC, connected=False, reason=reason,
                )

    @property
    def sender(self) -> Sender:
        """What takes all that the cube says."""
        return self.daemon.send

    @property
    def device(self) -> dict[str, Any]:
        """What the cube is presented with."""
        return self.cube.device

    async def attach(self) -> None:
        """
        Make the cube the source of the session.

        Raises:
            ProtocolError: The daemon does not take it.

        """
        if self.cube.followed is None:
            return

        self.waiting = False
        # From here on, what the cube does follows the request on the
        # same connection
        self.cube.send = self.sender
        try:
            await self.daemon.request(
                'source.attach',
                sid=self.sid,
                device=self.device,
                facelets=self.cube.followed.facelets,
            )
        except ProtocolError:
            self.cube.send = None
            raise

        self.tell_cube()
        await self.cube.describe()

    async def on_cube_lost(self) -> None:
        """Say that the cube is gone, the daemon being told already."""
        self.waiting = True
        self.tell_cube()
        SOUND_PLAYER.cube_disconnected()
        await self.screen.wipe()
        self.screen.say('The cube is gone.', 'bad')
        await self.prompt()

    async def replace_cube(self, char: str) -> None:
        """
        Look for the lost cube again, or go on by hand.

        Args:
            char: The key answering the question.

        """
        await self.screen.wipe()
        if char == MANUAL_KEY:
            self.waiting = self.cube.needed = False
            self.tell_cube()
            await self.ask('source.detach')
            return

        found = await self.look_for_cube(fallback='')
        if found:
            try:
                await self.attach()
            except GoneError:
                logger.info('The daemon left while the cube came back')
        else:
            await self.prompt()

    # The keys

    def on_typed(self, key: Key) -> None:
        """
        Queue a key.

        Args:
            key: The key, dated.

        """
        self.put(partial(self.on_key, key))

    async def on_key(self, key: Key) -> None:
        """
        Do what a key means where the session stands.

        Args:
            key: The key.

        """
        if key.clock < self.asked or self.leaving:
            logger.info('Key %r pressed too early', key.char)
            return

        quitting = key.char in QUIT_KEYS

        if self.state == 'saving':
            await self.settle(key.char)
        elif self.state == 'solving':
            await self.ask('attempt.stop', clock=key.clock)
        elif quitting:
            await self.ask('session.close')
        elif self.asking_cube:
            await self.replace_cube(key.char)
        elif self.state == 'scrambling':
            await self.end_scramble(key.clock)
        elif self.state in {'scrambled', 'inspecting'}:
            await self.ask('attempt.start', clock=key.clock, cause='key')

    async def end_scramble(self, clock: int) -> None:
        """
        Do what a key means in front of a scramble.

        On a cube it asks for another one. By hand it says that the
        scramble is applied, and starts the time as well when there is
        no inspection.

        Args:
            clock: Date of the key.

        """
        if 'attempt.scrambled' not in self.accepts:
            await self.ask('attempt.skip')
            return

        await self.ask('attempt.scrambled', clock=clock)
        if not self.options.countdown:
            await self.ask('attempt.start', clock=clock, cause='key')

    async def settle(self, char: str) -> None:
        """
        Answer the prompt of an attempt.

        Args:
            char: The key pressed.

        """
        if char == HELP_CHAR:
            self.screen.clear_line(full=True)
            self.screen.help_lines()
            self.asked = time.perf_counter_ns()
            return

        verdict = VERDICT_KEYS.get(char, 'save')
        if verdict not in self.accepts['attempt.settle']:
            verdict = 'save'

        await self.ask(
            'attempt.settle',
            verdict=verdict,
            then='close' if char in CLOSING_KEYS else 'next',
            **self.rate(char),
        )

    def rate(self, char: str) -> dict[str, int]:  # ruff: ignore[unused-method-parameter, unused-self]
        """
        Read a rating in the key deciding of an attempt.

        Args:
            char: The key pressed.

        Returns:
            What to add to the decision, nothing for a solve.

        """
        return {}

    async def on_timeout(self, number: int) -> None:
        """
        Start the solve, the inspection being over.

        Args:
            number: The inspection it is about.

        """
        if self.state == 'inspecting' and number == self.inspections:
            SOUND_PLAYER.la_4()
            await self.ask(
                'attempt.start',
                clock=time.perf_counter_ns(), cause='timeout',
            )

    async def prompt(self) -> None:
        """Ask again what the session waits for."""
        self.offer_keys()
        if self.state == 'saving' and self.shown:
            self.screen.settle_line(self.accepts['attempt.settle'])
            self.screen.spell_keys()
        elif self.asking_cube:
            self.screen.spell_keys()
        self.asked = time.perf_counter_ns()

    # The events

    async def on_info(self, data: dict[str, Any]) -> None:
        """
        Note who takes part in the session.

        Args:
            data: What it is.

        """
        self.info = data

    async def on_scramble(self, data: dict[str, Any]) -> None:
        """
        Note the scramble, shown once it can be applied.

        Args:
            data: The scramble.

        """
        self.scramble = data

    async def on_progress(self, data: dict[str, Any]) -> None:
        """
        Show how the scramble goes.

        Args:
            data: The progress.

        """
        self.screen.progress_line(data)
        if data['status'] == Status.ON_TRACK:
            await self.cube.learn_hold(data['applied'])

    async def on_step(self, data: dict[str, Any]) -> None:
        """
        Leave a step to the next frame of the stopwatch.

        Args:
            data: The step.

        """
        self.screen.steps.append(data)

    async def on_state(self, data: dict[str, Any]) -> None:
        """
        Show the state the attempt enters.

        Args:
            data: The state.

        """
        self.state = data['state']
        self.accepts = data['accepts']
        at = self.local_date(data.get('at'))
        self.cube.set_state(self.state, at)

        if self.state == 'scrambling':
            await self.show_scramble(
                cubed='attempt.scrambled' not in self.accepts,
            )
        elif self.state == 'scrambled':
            self.screen.scramble_done()
        elif self.state == 'inspecting':
            await self.screen.still()
            self.inspect(data['countdown'], at)
        elif self.state == 'inspected':
            await self.screen.still()
        elif self.state == 'solving':
            await self.screen.still()
            self.screen.start_stopwatch(at)
        elif self.state == 'stop':
            await self.screen.stop_stopwatch(at)

        self.tell_session()
        await self.prompt()

    @staticmethod
    def local_date(at: int | None) -> int:
        """
        Read a date of the daemon on the clock of this client.

        Args:
            at: The date, which another client may have given.

        Returns:
            The date, or now when it is on another clock.

        """
        now = time.perf_counter_ns()
        if at is None or not 0 <= now - at < CLOCK_REACH:
            return now

        return at

    async def show_scramble(self, *, cubed: bool) -> None:
        """
        Show the scramble to apply.

        Args:
            cubed: Whether a cube tells how it goes.

        """
        self.screen.drop_scramble(
            self.scramble['oriented'], self.scramble['index'],
        )
        await self.screen.wipe()
        self.screen.bluetooth_interface = (
            self.cube.bluetooth_interface if cubed else None
        )
        # The room left to the scramble depends on the keys under it
        self.offer_keys()
        self.screen.scramble_line(self.scramble)

    def inspect(self, countdown: float, at: int) -> None:
        """
        Run the inspection, whose end is this client's to tell.

        Args:
            countdown: Its length.
            at: Its start.

        """
        age = time.perf_counter_ns() - at
        if age > FRESH:
            countdown = max(countdown - age / SECOND, 0)

        self.inspections += 1
        self.screen.start_inspection(countdown)
        asyncio.get_running_loop().call_later(
            countdown, self.put,
            partial(self.on_timeout, self.inspections),
        )

    async def on_result(self, data: dict[str, Any]) -> None:
        """
        Note what the attempt is worth, shown with its averages.

        Args:
            data: The result.

        """
        self.pending = self.build_solve(data['solve'], data['counter'])
        self.pending_saved = data['saved']
        self.records = []
        self.shown = False

    async def on_record(self, data: dict[str, Any]) -> None:
        """
        Note a record.

        Args:
            data: The record.

        """
        self.records.append(data)

    async def on_stats(self, data: dict[str, Any]) -> None:
        """
        Note the averages, and show the result they go with.

        Args:
            data: The averages.

        """
        self.stats = data
        if self.pending is not None and not self.shown:
            await self.show_result()

    async def show_result(self) -> None:
        """Show the attempt that just stopped."""
        if self.pending is None:
            return

        await self.screen.wipe()
        self.screen.result_line(self.pending, self.stats, self.records)
        self.shown = True

        if self.lacking:
            self.screen.say(
                'This solve is not saved, deciding tries again.', 'bad',
            )

    @property
    def lacking(self) -> bool:
        """Tell whether the attempt should be in its file, and is not."""
        return not self.pending_saved and not self.options.free_play

    def build_solve(self, data: dict[str, Any], rank: int) -> Solve:
        """
        Make a solve of what is stored.

        Args:
            data: The solve, as it is stored.
            rank: Its rank in the session.

        Returns:
            The solve, analysed the way the command line asks.

        """
        name = self.info['name']
        solve = Solve(
            **data,
            session='' if name == 'default' else name,
            cube_size=self.options.cube,
            solve_id=rank,
        )
        solve.method_name = self.options.method
        solve.orientation = self.options.orientation

        return solve

    async def on_solve(self, data: dict[str, Any]) -> None:
        """
        Note an attempt nothing can change any more.

        Args:
            data: The solve.

        """
        solve, self.pending = self.pending, None
        self.attempts += 1
        self.scrambles_used += 1
        if solve is None:
            return

        changed = data['flag'] != solve.flag
        if changed:
            # Another solve, the figures of this one being read already
            solve = self.build_solve(
                {**solve.as_save, 'flag': data['flag']}, solve.solve_id,
            )

        self.count(solve)
        if self.options.free_play:
            return

        await self.screen.wipe()
        self.screen.verdict_line(*self.verdict(solve, changed=changed))
        SOUND_PLAYER.save_confirmed()

    def verdict(
            self, solve: Solve, *, changed: bool,
    ) -> tuple[str, MessageKind]:
        """
        Tell what became of an attempt that is kept.

        Args:
            solve: The attempt.
            changed: Whether its penalty is not the one it stopped with.

        Returns:
            The words after its name, and what the light tells.

        """
        time = format_time(solve.final_time).strip()
        if solve.flag == DNF:
            return VERDICT_MESSAGES[DNF] if changed else ('saved as DNF', 'bad')

        message, kind = (
            VERDICT_MESSAGES.get(solve.flag, KEPT) if changed else SAVED
        )
        message = f'{ message }  [bold text]{ time }[/bold text]'
        if not changed and self.stats.get('delta'):
            message += f' { format_delta(self.stats["delta"]) }'

        return message, kind

    async def on_cancel(self, data: dict[str, Any]) -> None:
        """
        Forget an attempt.

        Args:
            data: Why it is.

        """
        reason = data['reason']
        self.pending = None
        if reason == 'skipped':
            self.screen.close_scramble('skipped')
        await self.screen.wipe()

        if reason == 'retried':
            self.screen.verdict_line(self.retried_message, 'none')
            SOUND_PLAYER.save_discarded()
            return

        self.scrambles_used += 1
        if reason in COUNTED_REASONS:
            self.attempts += 1
        if reason == 'discarded':
            self.screen.verdict_line(self.discarded_message, 'none')
            SOUND_PLAYER.save_discarded()
        elif reason in LOST_MESSAGES:
            self.screen.say(LOST_MESSAGES[reason], 'bad')

    @property
    def retried_message(self) -> str:
        """What is said of an attempt made again."""
        return 'discarded, the same scramble comes back'

    @property
    def discarded_message(self) -> str:
        """What is said of an attempt taken back."""
        return 'discarded'

    def exhausted(self) -> None:
        """Say that the daemon has nothing left to draw."""
        self.screen.say('All scrambles completed!', 'good')

    async def on_end(self, data: dict[str, Any]) -> None:
        """
        End the session, unless it goes on with another daemon.

        Args:
            data: Why it ends.

        """
        await self.screen.wipe()
        self.state = ''
        self.footer.offer(cubed=False)

        if data['reason'] == 'stopped' and not self.leaving:
            # The connection closes next, and tells whether the daemon
            # comes back
            return

        self.reason = data['reason']

        asked = self.request['solves']
        if self.reason == 'completed' and not (
                asked and self.attempts >= asked
        ):
            self.exhausted()
        elif self.reason == 'crashed':
            self.code = 1
            self.screen.say(
                'The session crashed in the daemon, see its log.', 'bad',
            )

    async def on_stopping(self, data: dict[str, Any]) -> None:
        """
        Note that the daemon leaves.

        Args:
            data: Whether it comes back.

        """
        self.stopping = True
        self.restarting = data['restart']

    # Once it is over

    async def summarize(self) -> None:
        """Say what the session was worth."""
        await self.screen.wipe()
        # A free play belongs to no session
        name = '' if self.options.free_play else self.info.get('name', '')
        if self.chained:
            print_step_summary(self.options, name, self.solves)
            return

        print_session_summary(
            self.options, name, self.solves, await self.earlier_solves(),
        )

    async def earlier_solves(self) -> list[Solve]:
        """
        Ask for the solves done before this session.

        Returns:
            The solves, oldest first, none when the daemon is gone.

        """
        if self.options.free_play or not self.info:
            return []

        stored = await self.read_history()
        done = {
            (solve.date, solve.time, str(solve.raw_scramble))
            for solve in self.solves
        }

        return [
            self.build_solve(data, rank)
            for rank, data in enumerate(stored, 1)
            if (data['date'], data['time'], data['scramble']) not in done
        ]

    async def read_history(self) -> list[Any]:
        """
        Ask for the solves of this session, whoever did them.

        Returns:
            The solves as they are stored, none when they are out of
            reach.

        """
        try:
            return await self.ask_history(
                '' if self.info['name'] == 'default' else self.info['name'],
            )
        except (GoneError, ProtocolError) as error:
            logger.warning('No history: %s', error)
            self.screen.say(
                'The former solves are out of reach, '
                'only this session is summed up.', 'caution',
            )

        return []

    async def ask_history(self, name: str) -> list[Any]:
        """
        Ask the daemon for what the session holds.

        Args:
            name: Name of the session.

        Returns:
            The solves as they are stored, oldest first.

        """
        return await stored_solves(
            self.daemon.request, kind=self.kind,
            cube_size=self.options.cube, session=name,
        )
