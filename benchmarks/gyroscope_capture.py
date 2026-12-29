"""
The one session measuring the gyroscope of a cube, dictated to a human.

Each cue is read, waited for, done, checked at once, and done again when it
went wrong. Everything the cube says is written as it comes: a session cut
short goes on from the same cue, by the same command.

    python -m benchmarks.gyroscope_capture --list      # What is asked for
    python -m benchmarks.gyroscope_capture --demo      # Without a cube
    python -m benchmarks.gyroscope_capture --simulate  # All of it, at once
    python -m benchmarks.gyroscope_capture             # The session

Nothing goes to the daemon, no solve is written. The cube comes from the
configuration of the user, `-b` choosing among several.

The checks read the quaternions by plain geometry, never by the detector
this recording will judge.
"""
# ruff: file-ignore[print]
import argparse
import asyncio
import json
import math
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC
from datetime import datetime
from pathlib import Path
from random import Random
from typing import Any
from typing import Final
from typing import NamedTuple

from cubing_algs.parsing import parse_moves
from cubing_algs.scrambler import scramble
from cubing_algs.vcube import VCube
from rich.console import Console

from benchmarks.gyroscope_cues import BLOCKS
from benchmarks.gyroscope_cues import HOME
from benchmarks.gyroscope_cues import TRIAL
from benchmarks.gyroscope_cues import Block
from benchmarks.gyroscope_cues import Cue
from benchmarks.gyroscope_cues import describe_hold
from benchmarks.gyroscope_geometry import HOLDS
from benchmarks.gyroscope_geometry import IDENTITY
from benchmarks.gyroscope_geometry import find_up
from benchmarks.gyroscope_geometry import find_yaw
from benchmarks.gyroscope_geometry import measure_angle
from benchmarks.gyroscope_geometry import name_face
from benchmarks.gyroscope_geometry import quarters_of
from benchmarks.gyroscope_geometry import reported_moves
from benchmarks.gyroscope_geometry import show_face
from benchmarks.gyroscope_geometry import widest_angle
from benchmarks.gyroscope_stage import Stage
from benchmarks.gyroscope_stage import View
from term_timer.bluetooth.annotations import EventDict
from term_timer.bluetooth.gyroscope import Quaternion
from term_timer.bluetooth.interface import BluetoothInterface
from term_timer.client.keyboard import Key
from term_timer.client.keyboard import Keyboard
from term_timer.config import CubeDevice
from term_timer.constants import SECOND
from term_timer.engine.cube import FollowedCube
from term_timer.exceptions import CubeNotFoundError
from term_timer.interface.sounds import SOUND_PLAYER

CORPUS: Final = (
    Path(__file__).parents[1] / 'term_timer' / 'tests' / 'replays'
    / 'gan_gen4' / 'session.jsonl'
)

# Between two looks at the cube
TICK: Final = 0.05

# Degrees under which a cube is said not to move: whoever holds it shakes
STILL_ANGLE: Final = 6.0

# Seconds without moving: to be ready, to have done it, to be over with it
STILL_READY: Final = 0.6
STILL_DONE: Final = 0.4
STILL_END: Final = 2.0

# Seconds without anything after which it is not what was asked for: after
# rotations, after an algorithm, and a cube waiting on the table
PATIENCE: Final = 2.5
PATIENCE_MOVES: Final = 4.0
PATIENCE_PLACE: Final = 6.0

# Most seconds a cue lasts
CAP: Final = 10.0
CAP_MOVES: Final = 30.0

# Degrees a hold may be away from the one expected: more would be another
HOLD_ANGLE: Final = 42.0

# The same for a cube taken back: askew on the table, it is not in the hand
PLACE_ANGLE: Final = 25.0

# Fewest degrees telling that something happened
MOVED_ANGLE: Final = 25.0

# Degrees left out of the widest angle of a cue: samples are 90 ms apart
WIDEST_MARGIN: Final = 45.0

# Most seconds between two samples
SAMPLES_GAP: Final = 1.0

ATTEMPTS: Final = 3

# What is kept of the hardware: neither address nor serial number
HARDWARE_KEYS: Final = frozenset({
    'event', 'clock', 'hardware_name', 'hardware_version',
    'software_version', 'gyroscope_enabled', 'gyroscope_ready',
})

# What an event carries that is told elsewhere, or that JSON cannot spell
DROPPED_KEYS: Final = frozenset({'timestamp', 'local_timestamp', 'state'})


Builder = Callable[
    [asyncio.Queue[list[EventDict] | None]], BluetoothInterface,
]


class LostError(Exception):
    """The cube is gone."""


class PausedError(Exception):
    """Whoever holds the cube asked for a pause."""


class RedoneError(Exception):
    """Whoever holds the cube wants a cue again."""


class SkippedError(Exception):
    """The cue is of no interest, in a demonstration."""


class Recorder:
    """The file of the session, written line by line."""

    def __init__(self, path: Path, now: Callable[[], int]) -> None:
        """
        Open the file, reading what is there already.

        Args:
            path: The file.
            now: What gives the date.

        """
        self.now = now
        self.attempts: dict[str, int] = {}
        self.done: set[str] = set()

        path.parent.mkdir(parents=True, exist_ok=True)
        text = path.read_text('utf-8') if path.exists() else ''
        for line in text.splitlines():
            # The last one may be cut
            with suppress(json.JSONDecodeError):
                self.learn(json.loads(line))

        self.file = path.open('a', encoding='utf-8')
        if text and not text.endswith('\n'):
            self.file.write('\n')
        self.resumed = bool(self.attempts)

    def learn(self, entry: dict[str, Any]) -> None:
        """
        Learn where the session is.

        Args:
            entry: A line of the file.

        """
        if entry['event'] == 'result':
            name = entry['id']
            self.attempts[name] = self.attempts.get(name, 0) + 1
            if entry['good']:
                self.done.add(name)
        elif entry['event'] == 'redo':
            self.attempts.pop(entry['id'], None)
            self.done.discard(entry['id'])

    def write(self, event: str, **data: object) -> None:
        """
        Write a line.

        Args:
            event: What it is.
            data: What there is to say of it.

        """
        entry = {'event': event, 'clock': self.now(), **data}
        self.learn(entry)
        self.file.write(f'{ json.dumps(entry, ensure_ascii=False) }\n')
        self.file.flush()

    def write_event(self, event: EventDict) -> None:
        """
        Write what a cube says.

        Args:
            event: The event.

        """
        data: dict[str, Any] = {
            key: value for key, value in event.items()
            if key not in DROPPED_KEYS
        }
        if event['event'] == 'hardware':
            data = {
                key: value for key, value in data.items()
                if key in HARDWARE_KEYS
            }
        if 'quaternion' in data:
            data['quaternion'] = {
                key: round(value, 5)
                for key, value in data['quaternion'].items()
            }
        # Its own date, then the one it was read at
        clock = data.pop('clock')
        name = data.pop('event')
        self.write(name, **{'clock': clock, 'read': self.now(), **data})

    def is_over(self, cue: Cue) -> bool:
        """
        Tell whether a cue is not to be asked for anymore.

        Args:
            cue: The cue.

        Returns:
            Whether it went well, or wrong too many times.

        """
        return (
            cue.id in self.done or self.attempts.get(cue.id, 0) >= ATTEMPTS
        )


class Watched:
    """The cube, as its last words tell it."""

    def __init__(self, now: Callable[[], int]) -> None:
        """
        Know nothing yet.

        Args:
            now: What gives the date.

        """
        self.now = now
        self.quaternion: Quaternion | None = None
        self.rest = IDENTITY
        self.still_since = 0
        self.sampled = 0
        self.cube: FollowedCube | None = None
        self.gyroscope: bool | None = None

        # Since the start of the cue
        self.origin = IDENTITY
        self.widest = 0.0
        self.gap = 0.0
        self.moves: list[str] = []
        self.moved = 0

    def start(self) -> None:
        """Watch from now on."""
        self.origin = self.quaternion or IDENTITY
        self.widest = 0.0
        self.gap = 0.0
        self.moves = []
        self.moved = self.now()
        self.sampled = self.now()

    def take(self, event: EventDict) -> None:
        """
        Take what the cube says.

        Args:
            event: The event.

        """
        data: Any = event
        name = event['event']
        if name == 'gyro':
            self.follow(Quaternion.from_dict_raw(data['quaternion']))
        elif name in {'move', 'move_history'}:
            self.moves.append(data['move'])
            self.moved = self.now()
            if self.cube is not None:
                self.cube.follow(data['move'])
        elif name == 'facelets':
            # Asked for while nothing turns: the word of the cube wins
            self.cube = FollowedCube(data['facelets'])
        elif name in {'hardware', 'gyro-config'}:
            self.gyroscope = data.get('gyroscope_enabled', self.gyroscope)

    def follow(self, quaternion: Quaternion) -> None:
        """
        Follow the orientation of the cube.

        Args:
            quaternion: Where it is now.

        """
        now = self.now()
        self.quaternion = quaternion.normalize()
        self.gap = max(self.gap, (now - self.sampled) / SECOND)
        self.sampled = now
        self.widest = max(
            self.widest, measure_angle(self.origin, self.quaternion),
        )
        if measure_angle(self.rest, self.quaternion) > STILL_ANGLE:
            self.rest = self.quaternion
            self.still_since = now

    def grip(self, hold: str) -> Quaternion:
        """
        Tell how who holds the cube is turned, and tilts it.

        Args:
            hold: The hold the cube is in.

        Returns:
            What is left of its orientation without that hold.

        """
        return (self.quaternion or IDENTITY).multiply(
            HOLDS[hold].conjugate(),
        )

    @property
    def silence(self) -> float:
        """Seconds since the last sample."""
        return (self.now() - self.sampled) / SECOND

    @property
    def still(self) -> float:
        """Seconds without moving, neither the cube nor its faces."""
        return (self.now() - max(self.still_since, self.moved)) / SECOND


class CubeLink:
    """The link with the cube, all that comes from it being written."""

    def __init__(
            self,
            recorder: Recorder,
            build: Builder,
            device: CubeDevice,
    ) -> None:
        """
        Prepare the link, nothing being connected yet.

        Args:
            recorder: Where all is written.
            build: What makes the interface filling a queue.
            device: The cube looked for.

        """
        self.recorder = recorder
        self.build = build
        self.device = device

        self.watched = Watched(recorder.now)
        self.queue: asyncio.Queue[list[EventDict] | None] = asyncio.Queue()
        self.interface: BluetoothInterface | None = None
        self.reader: asyncio.Task[None] | None = None
        self.lost = True

    async def open(self) -> bool:
        """
        Connect to the cube.

        Returns:
            Whether it answered, its gyroscope included.

        """
        await self.close()
        self.watched = Watched(self.recorder.now)
        self.queue = asyncio.Queue()
        self.interface = self.build(self.queue)
        address = self.device.address
        try:
            if not address:
                found = await self.interface.scan(
                    None, self.device.scan_addresses,
                )
                if not found:
                    return False
                address = found.address
            await self.interface.__aenter__(address, use_gyroscope=True)
        except CubeNotFoundError:
            return False

        self.lost = False
        self.recorder.write('link', connected=True)
        self.reader = asyncio.create_task(self.read())
        await self.interface.send_init_commands()

        asked = False
        for _ in range(int(10 / TICK)):
            await asyncio.sleep(TICK)
            if self.watched.cube and self.watched.quaternion:
                return True
            if self.watched.gyroscope is False and not asked:
                asked = True
                await self.interface.send_command('REQUEST_ENABLE_GYRO')

        await self.close()

        return False

    async def close(self) -> None:
        """Let the cube go."""
        if self.reader is not None:
            self.reader.cancel()
            with suppress(asyncio.CancelledError):
                await self.reader
            self.reader = None
        if self.interface is not None:
            await self.interface.__aexit__(None, None, None)
            self.interface = None

    async def read(self) -> None:
        """Write and follow all the cube says."""
        while (events := await self.queue.get()) is not None:
            for event in events:
                if event['event'] == 'disconnect':
                    self.recorder.write('link', connected=False)
                    self.lost = True
                    return
                self.recorder.write_event(event)
                self.watched.take(event)


class Moment(NamedTuple):
    """Where the session is, for the hand of a simulated cube."""

    phase: str = ''
    cue: Cue | None = None
    attempt: int = 0
    scramble: str = ''


class Conductor:
    """What dictates the cues, and checks what comes of them."""

    def __init__(
            self,
            recorder: Recorder,
            stage: Stage,
            cube: CubeLink,
            *,
            sounds: bool = True,
            demo: bool = False,
    ) -> None:
        """
        Prepare the session.

        Args:
            recorder: Where all is written.
            stage: Where the cues are shown.
            cube: The link with the cube.
            sounds: Whether to play them.
            demo: Whether a cue may be skipped.

        """
        self.recorder = recorder
        self.stage = stage
        self.cube = cube
        self.now = recorder.now
        self.sounds = sounds
        self.demo = demo

        self.moment = Moment()
        self.asked = ''
        self.pressed = asyncio.Event()
        self.quitting = asyncio.Event()
        # Last cue whose GO was given
        self.last: Cue | None = None
        # Where the front is for the sensor, once moves proved it
        self.yaw: float | None = None

    @property
    def watched(self) -> Watched:
        """The cube, as its last words tell it."""
        return self.cube.watched

    # What is asked for

    def press(self, key: Key) -> None:
        """
        Take a key.

        Args:
            key: The key.

        """
        name = key.char.lower()
        if name == 'q':
            self.quitting.set()
        elif name in {' ', 'r', 'f', 'o'} or (name == 'n' and self.demo):
            self.asked = name
            self.pressed.set()

    def play(self, sound: str) -> None:
        """
        Play a sound.

        Args:
            sound: Its name.

        """
        if self.sounds:
            getattr(SOUND_PLAYER, sound)()

    def show(
            self, view: View, cue: Cue | None = None, scramble: str = '',
    ) -> None:
        """
        Show something, and note the phase when it changes.

        Args:
            view: What to show.
            cue: What it is about.
            scramble: What a simulated hand has to follow.

        """
        moment = Moment(
            view.phase, cue,
            self.recorder.attempts.get(cue.id, 0) if cue else 0, scramble,
        )
        if moment != self.moment:
            self.moment = moment
            self.recorder.write(
                'phase', phase=view.phase, id=cue.id if cue else '',
                attempt=moment.attempt,
            )
        self.stage.show(view)

    async def tick(self) -> None:
        """
        Let some time go, then look at what happened.

        Raises:
            LostError: The cube is gone.
            PausedError: A pause was asked for.
            RedoneError: A cue was asked for again.
            SkippedError: The cue is to be skipped.

        """
        await asyncio.sleep(TICK)
        asked, self.asked = self.asked, ''
        if self.cube.lost:
            raise LostError
        if asked == ' ':
            raise PausedError
        if asked == 'r' and self.last is not None:
            raise RedoneError
        if asked == 'n':
            raise SkippedError
        if asked == 'f' and self.watched.quaternion:
            self.yaw = None

    async def wait(self, seconds: float) -> None:
        """
        Wait for some time.

        Args:
            seconds: How long.

        """
        end = self.now() + int(seconds * SECOND)
        while self.now() < end:
            await self.tick()

    async def wait_key(self, *keys: str) -> str:
        """
        Wait for a key, for as long as it takes.

        Args:
            keys: The ones waited for.

        Returns:
            The one pressed.

        """
        self.asked = ''
        while self.asked not in keys:
            self.pressed.clear()
            await self.pressed.wait()
        key, self.asked = self.asked, ''

        return key

    # A cue

    def misheld(self, cue: Cue) -> str:
        """
        Tell what is wrong with the hold of the cube before a cue.

        Args:
            cue: The cue.

        Returns:
            What to say of it, nothing when it is right.

        """
        quaternion = self.watched.quaternion
        if quaternion is None or self.watched.silence > SAMPLES_GAP:
            return 'Le gyroscope ne dit rien : bouge un peu le cube.'
        if find_up(quaternion) != cue.start[0]:
            return f'Mets-toi en prise { describe_hold(cue.start) }.'
        if self.yaw is not None:
            away = find_yaw(self.watched.grip(cue.start)) - self.yaw
            if abs((away + 180) % 360 - 180) > HOLD_ANGLE:
                return (
                    f'Mets-toi en prise { describe_hold(cue.start) }. '
                    "Si c'est déjà le cas, appuie sur F."
                )

        return ''

    async def prepare(self, view: View, cue: Cue) -> None:
        """
        Count down, once the cube is held as it has to be.

        Args:
            view: The cue, as it is shown.
            cue: The cue.

        """
        while True:
            wrong = self.misheld(cue)
            if wrong or self.watched.still < STILL_READY:
                self.show(view._replace(
                    phase='ready', note=wrong or 'Ne bouge plus…',
                    hold=describe_hold(cue.start) if wrong else view.hold,
                ), cue)
                await self.tick()
                continue

            held = self.watched.quaternion or IDENTITY
            for digit in ('3', '2', '1'):
                self.show(view._replace(phase='ready', big=digit), cue)
                self.play('metronome_tick')
                await self.wait(1)
                if measure_angle(
                        held, self.watched.quaternion or IDENTITY,
                ) > 2 * STILL_ANGLE:
                    break
            else:
                return

    async def perform(self, view: View, cue: Cue) -> str:
        """
        Give the GO, and wait for the cue to be done.

        Args:
            view: The cue, as it is shown.
            cue: The cue.

        Returns:
            What went wrong, nothing when it went well.

        """
        watched = self.watched
        expected = reported_moves(cue.algorithm, cue.start)
        patience, cap = find_limits(cue)

        watched.start()
        self.last = cue
        self.show(view._replace(phase='do', big='GO'), cue)
        self.play('la_4')
        begin = self.now()

        if cue.kind == 'still':
            return await self.keep_still(view, cue)

        told = False
        while True:
            await self.tick()
            wrong = (
                find_wrong_moves(watched.moves, expected)
                or find_wrong_way(watched, cue)
            )
            if watched.silence > SAMPLES_GAP:
                return 'Le gyroscope a cessé de répondre.'
            if not wrong and not told and watched.still >= STILL_DONE:
                # Said once: a hand that shakes is not told to go again
                told = True
                self.play('solve_step')
                self.show(view._replace(phase='hold'), cue)
            if not wrong and watched.still >= STILL_END:
                break

            happened = watched.moves or watched.widest > MOVED_ANGLE
            if wrong and happened and watched.still >= patience:
                return wrong
            if self.now() - begin > cap * SECOND:
                return wrong if happened else "Je n'ai rien vu bouger."

        if watched.gap > SAMPLES_GAP:
            return 'Le gyroscope a eu un trou.'

        return ''

    async def keep_still(self, view: View, cue: Cue) -> str:
        """
        Wait for nothing to happen.

        Args:
            view: The cue, as it is shown.
            cue: The cue.

        Returns:
            What went wrong, nothing when it went well.

        """
        watched = self.watched
        end = self.now() + int(cue.seconds * SECOND)
        while (left := end - self.now()) > 0:
            self.show(view._replace(
                phase='do', note=f'Encore { math.ceil(left / SECOND) } s',
            ), cue)
            await self.tick()
            if watched.moves:
                return 'Une face a tourné.'
            if watched.widest > cue.angle:
                return 'Le cube a bougé.'
            if watched.silence > SAMPLES_GAP:
                return 'Le gyroscope a cessé de répondre.'
        self.play('solve_step')

        return ''

    async def solve(self, view: View, cue: Cue) -> str:
        """
        Go through a whole solve, at the pace of whoever holds the cube.

        Args:
            view: The cue, as it is shown.
            cue: The cue.

        Returns:
            Nothing, a solve cannot go wrong.

        """
        watched = self.watched
        rng = Random(cue.id)  # ruff: ignore[suspicious-non-cryptographic-random-usage]
        moves = str(scramble(3, rng=rng))
        home = describe_hold(HOME)

        while not (watched.cube and watched.cube.is_solved):
            self.show(view._replace(
                phase='scramble', note="Résous d'abord le cube.",
            ), cue)
            await self.tick()

        states = scrambled_states(moves)
        while True:
            progress, undo = follow_scramble(
                states, moves, watched.cube.facelets, watched.moves,
            )
            if progress is None:
                break
            self.show(view._replace(
                phase='scramble', say='Mélange le cube.', notation=progress,
                hold=home, note=f'Défais : { undo }' if undo else '',
            ), cue, scramble=moves)
            await self.tick()

        watched.start()
        self.last = cue
        self.recorder.write('scramble', id=cue.id, moves=moves)
        self.play('solve_scrambled')
        while not watched.cube.is_solved:
            self.show(view._replace(
                phase='do', say='Inspecte, puis résous à ton rythme.',
            ), cue)
            await self.tick()

        self.play('solve_success')
        while watched.still < STILL_END:
            self.show(view._replace(phase='hold'), cue)
            await self.tick()

        return ''

    async def conduct(self, block: Block, cue: Cue) -> None:
        """
        Take a cue from its reading to its result.

        Args:
            block: The block it belongs to.
            cue: The cue.

        """
        place = block.cues.index(cue) + 1
        attempt = self.recorder.attempts.get(cue.id, 0)
        view = View(
            'read',
            head=(
                f' { block.id }. { block.name }   '
                f'{ place }/{ len(block.cues) }'
                f'{ f"   essai { attempt + 1 }" if attempt else "" } '
            ),
            say=cue.say, notation=cue.algorithm,
            hold='' if cue.start == HOME else describe_hold(cue.start),
        )
        self.recorder.write(
            'cue', id=cue.id, block=block.id, kind=cue.kind,
            start=cue.start, algorithm=cue.algorithm, pace=cue.pace,
            front_free=cue.front_free, reserved=cue.reserved,
            attempt=attempt,
        )

        if cue.kind == 'solve':
            self.watched.start()
            wrong = await self.solve(view, cue)
        else:
            self.show(view, cue)
            await self.wait(cue.reading)
            await self.prepare(view, cue)
            grip = self.watched.grip(cue.start)
            wrong = await self.perform(view, cue)
            if not wrong:
                self.learn_front(cue, find_yaw(grip))

        self.recorder.write('result', id=cue.id, good=not wrong, reason=wrong)
        self.play('solve_failed' if wrong else 'save_confirmed')
        again = wrong and not self.recorder.is_over(cue)
        self.show(view._replace(
            phase='bad' if wrong else 'good', say=wrong or cue.say,
            note='' if again or not wrong else 'Tant pis, on passe.',
        ), cue)
        await self.wait(1.5)

        away = cue.start != HOME or cue.end != HOME
        self.show(View(
            'back', head=view.head,
            say='Reviens en prise de départ.' if away else 'Relâche.',
            hold=describe_hold(HOME) if away else '',
        ), cue)
        await self.wait(4 if away else 2)

    def learn_front(self, cue: Cue, yaw: float) -> None:
        """
        Learn where the front is, when a cue proves it.

        The moves of an algorithm do, on two axes. A rotation alone only
        follows whoever turns slowly on their chair.

        Args:
            cue: A cue that went well.
            yaw: Where the front was before it.

        """
        if cue.front_free:
            self.yaw = None
        elif self.yaw is not None or reported_moves(cue.algorithm, cue.start):
            self.yaw = yaw

    # The session

    async def pause(self, view: View) -> str:
        """
        Wait for a key, the cube being free.

        Args:
            view: What to show meanwhile.

        Returns:
            The key.

        """
        self.show(view)
        self.moment = Moment(view.phase)

        if view.phase == 'end':
            return await self.wait_key(' ', 'o')

        key = await self.wait_key(' ')
        # A move missed would make the scrambles impossible to follow
        if self.cube.interface is not None and not self.cube.lost:
            await self.cube.interface.send_command('REQUEST_FACELETS')

        return key

    async def reconnect(self) -> None:
        """Look for the cube until it is there."""
        while True:
            self.show(View(
                'lost', say='Je cherche le cube. Tourne une face pour le '
                'réveiller.', keys='Q : quitter, tout est gardé',
            ))
            if await self.cube.open():
                return
            await asyncio.sleep(2)

    async def run_block(self, block: Block) -> None:
        """
        Go through what is left of a block.

        Args:
            block: The block.

        """
        rest = 'Pose le cube, et souffle.'
        announced = False
        while cues := [
                cue for cue in block.cues if not self.recorder.is_over(cue)
        ]:
            cue = cues[0]
            if self.cube.lost:
                await self.reconnect()
            if not announced:
                announced = True
                await self.pause(View(
                    'pause', head=f' { block.id }. { block.name } ',
                    say=block.advice,
                    note=(
                        f'{ len(cues) } consignes, environ '
                        f'{ block.minutes } min. { rest }'
                    ),
                    keys='Espace : commencer    Q : quitter',
                ))
            try:
                await self.conduct(block, cue)
            except LostError:
                # Looked for as soon as the next cue is
                continue
            except PausedError:
                await self.pause(View(
                    'pause', say='La consigne reprendra depuis son début.',
                    note=rest, keys='Espace : reprendre    Q : quitter',
                ))
            except RedoneError:
                if self.last is not None:
                    self.recorder.write('redo', id=self.last.id)
                    if self.last not in block.cues:
                        await self.run_block(find_block(self.last))
            except SkippedError:
                self.recorder.write(
                    'result', id=cue.id, good=True, reason='skipped',
                )

    async def run(self, blocks: tuple[Block, ...]) -> None:
        """
        Go through the whole session.

        Args:
            blocks: What to ask for.

        """
        while True:
            for block in blocks:
                await self.run_block(block)

            missed = [
                cue for block in blocks for cue in block.cues
                if cue.id not in self.recorder.done
            ]
            key = await self.pause(View(
                'end', say=(
                    'Tout est bon, merci !' if not missed else
                    f'Il manque { len(missed) } consigne(s).'
                ),
                note='\n'.join(cue.say for cue in missed),
                keys='Espace : terminer' if not missed else
                'O : les refaire maintenant    Espace : terminer',
            ))
            if key == ' ' or not missed:
                return
            for cue in missed:
                self.recorder.write('redo', id=cue.id)

    async def session(self, blocks: tuple[Block, ...]) -> None:
        """
        Run until it is over, or until whoever holds the cube quits.

        Args:
            blocks: What to ask for.

        """
        self.recorder.write(
            'run', started=datetime.now(tz=UTC).isoformat(timespec='seconds'),
        )
        tasks = (
            asyncio.create_task(self.run(blocks)),
            asyncio.create_task(self.quitting.wait()),
        )
        try:
            done, _ = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_COMPLETED,
            )
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.cube.close()


def find_wrong_moves(moves: list[str], expected: list[str]) -> str:
    """
    Tell what is wrong with the moves of a cube.

    Args:
        moves: What it reported.
        expected: The quarter turns it had to report.

    Returns:
        What to say of it, nothing when they are right.

    """
    quarters = [quarter for move in moves for quarter in quarters_of(move)]
    if len(quarters) > len(expected):
        return 'Une face a tourné en trop.'
    if len(quarters) < len(expected):
        return 'Il manque des coups.'
    if quarters and not same_state(quarters, expected):
        return 'Ce ne sont pas les coups demandés.'

    return ''


def find_wrong_way(watched: Watched, cue: Cue) -> str:
    """
    Tell what is wrong with where a cube went.

    Args:
        watched: The cube, watched since the start of the cue.
        cue: The cue.

    Returns:
        What to say of it, nothing when it went where it had to.

    """
    placed = cue.kind == 'place'
    fewest = cue.angle if placed else (
        widest_angle(cue.algorithm, cue.start) - WIDEST_MARGIN
    )
    if watched.widest < fewest:
        return "Le cube n'a pas assez bougé."

    quaternion = watched.quaternion or IDENTITY
    if cue.front_free:
        return (
            '' if find_up(quaternion) == cue.end[0]
            else 'La face du dessus a changé.'
        )

    target = watched.origin.multiply(
        HOLDS[cue.start].conjugate(),
    ).multiply(HOLDS[cue.end])
    if measure_angle(target, quaternion) > (
            PLACE_ANGLE if placed else HOLD_ANGLE
    ):
        return "Le cube n'est pas arrivé dans la bonne prise."

    return ''


def find_block(cue: Cue) -> Block:
    """
    Find the block of a cue.

    Args:
        cue: The cue.

    Returns:
        The block it belongs to.

    """
    return next(block for block in (TRIAL, *BLOCKS) if cue in block.cues)


def find_limits(cue: Cue) -> tuple[float, float]:
    """
    Tell how long to wait for a cue.

    Args:
        cue: The cue.

    Returns:
        The seconds without anything after which it went wrong, and the
        most it lasts.

    """
    if cue.kind == 'place':
        return PATIENCE_PLACE, CAP_MOVES
    if reported_moves(cue.algorithm, cue.start):
        return PATIENCE_MOVES, CAP_MOVES

    return PATIENCE, CAP


def same_state(moves: list[str], expected: list[str]) -> bool:
    """
    Tell whether two series of moves do the same to a cube.

    Args:
        moves: What was done.
        expected: What had to be.

    Returns:
        Whether they lead to the same state.

    """
    cubes = VCube(), VCube()
    for cube, turns in zip(cubes, (moves, expected), strict=True):
        cube.rotate(parse_moves(' '.join(turns)))

    return cubes[0].state == cubes[1].state


def scrambled_states(moves: str) -> dict[str, int]:
    """
    Tell the states a cube goes through while it is scrambled.

    Args:
        moves: The scramble, as whoever holds the cube reads it.

    Returns:
        How many moves are done in each state, a half turn begun either
        way counting for none.

    """
    cube = VCube()
    states = {cube.state: 0}
    for number, move in enumerate(moves.split(), 1):
        face = name_face(HOME, move)
        if move.endswith('2'):
            for half in (face[0], f"{ face[0] }'"):
                begun = cube.copy()
                begun.rotate(half)
                states.setdefault(begun.state, number - 1)
        cube.rotate(face)
        states[cube.state] = number

    return states


def follow_scramble(
        states: dict[str, int], moves: str, state: str, done: list[str],
) -> tuple[str | None, str]:
    """
    Tell what is left of a scramble.

    Args:
        states: The states it goes through.
        moves: The scramble.
        state: The state of the cube.
        done: The moves of the cube so far.

    Returns:
        The moves left, None when there is none, and those to undo before.

    """
    cube = VCube(state, size=3)
    undo: list[str] = []
    for move in [None, *reversed(done)]:
        if move is not None:
            back = str(parse_moves(move)[0].inverted)
            cube.rotate(back)
            undo.append(show_face(HOME, back))
        if cube.state in states:
            left = moves.split()[states[cube.state]:]
            if not left and not undo:
                return None, ''
            return ' '.join(left), ' '.join(undo)

    return moves, ' '.join(undo)


def show_list() -> None:
    """Tell everything that will be asked for."""
    for block in (TRIAL, *BLOCKS):
        print(f'\n{ block.id }. { block.name }, { block.minutes } min')
        print(f'   { block.advice }')
        for cue in block.cues:
            hold = '' if cue.start == HOME else (
                f'[{ describe_hold(cue.start) }] '
            )
            print(f'   - { hold }{ cue.say } { cue.algorithm }'.rstrip())


def summarize(recorder: Recorder) -> int:
    """
    Tell what the recording holds.

    Args:
        recorder: The recording.

    Returns:
        The exit code, 1 when something is missing.

    """
    whole = True
    for block in BLOCKS:
        good = sum(cue.id in recorder.done for cue in block.cues)
        whole = whole and good == len(block.cues)
        print(f'{ block.id }. { block.name:22}{ good }/{ len(block.cues) }')

    print('Complet.' if whole else 'Incomplet : la même commande reprend.')

    return 0 if whole else 1


async def capture(
        path: Path, selector: str | None, *, demo: bool, first: str,
) -> int:
    """
    Run the session in this terminal.

    Args:
        path: The file to write.
        selector: The cube.
        demo: Whether to simulate it.
        first: The block to begin with.

    Returns:
        The exit code.

    """
    from benchmarks.gyroscope_hand import Hand  # ruff: ignore[import-outside-top-level]

    device = CubeDevice.resolve(selector) or CubeDevice.discovered(
        prefer_known=True,
    )
    recorder = Recorder(path, time.perf_counter_ns)
    hand = Hand(time.perf_counter_ns) if demo else None
    conductor = Conductor(
        recorder, Stage(Console()),
        CubeLink(
            recorder, hand.connect if hand else BluetoothInterface, device,
        ),
        demo=demo,
    )
    SOUND_PLAYER.warm_up()

    blocks = (TRIAL, *BLOCKS)
    if first:
        names = [block.id for block in blocks]
        blocks = blocks[names.index(first):]
    elif recorder.resumed:
        blocks = BLOCKS

    playing = asyncio.create_task(hand.live(conductor)) if hand else None
    try:
        with (
                Keyboard(conductor.press, conductor.quitting.set),
                conductor.stage,
        ):
            await conductor.session(blocks)
    finally:
        if playing is not None:
            playing.cancel()

    return summarize(recorder)


def main(arguments: list[str]) -> int:
    """
    Run what was asked for.

    Args:
        arguments: What follows the name of the program.

    Returns:
        The exit code.

    """
    parser = argparse.ArgumentParser(
        prog='python -m benchmarks.gyroscope_capture',
    )
    parser.add_argument('-b', '--bluetooth', help='the cube, by its label')
    parser.add_argument('-o', '--output', type=Path, default=CORPUS)
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--demo', action='store_true')
    parser.add_argument('--simulate', action='store_true')
    parser.add_argument(
        '--from', dest='first', default='',
        choices=[block.id for block in (TRIAL, *BLOCKS)],
    )
    options = parser.parse_args(arguments)

    if options.list:
        show_list()
        return 0

    if options.simulate:
        from benchmarks.gyroscope_hand import simulate  # ruff: ignore[import-outside-top-level]

        with tempfile.TemporaryDirectory() as directory:
            return summarize(simulate(Path(directory) / 'session.jsonl'))

    if options.demo:
        with tempfile.TemporaryDirectory() as directory:
            return asyncio.run(capture(
                Path(directory) / 'session.jsonl', None,
                demo=True, first=options.first,
            ))

    return asyncio.run(capture(
        options.output, options.bluetooth, demo=False, first=options.first,
    ))


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
