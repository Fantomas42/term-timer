"""
A cube and the hand holding it, both simulated, for the capture.

The hand looks at what the session asks for, as a human does, and does it:
its quarter turns are never of 90 degrees, it shakes, it makes the mistakes
it is told to make, and its cube gets lost. In a simulated time, the whole
session lasts some seconds.
"""
import asyncio
import io
import math
import selectors
from collections.abc import Callable
from datetime import UTC
from datetime import datetime
from pathlib import Path
from random import Random
from typing import Any
from typing import Final
from typing import Self
from typing import override

from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube
from rich.console import Console

from benchmarks.gyroscope_capture import Conductor
from benchmarks.gyroscope_capture import CubeLink
from benchmarks.gyroscope_capture import Recorder
from benchmarks.gyroscope_cues import BLOCKS
from benchmarks.gyroscope_cues import HOME
from benchmarks.gyroscope_cues import TRIAL
from benchmarks.gyroscope_cues import Cue
from benchmarks.gyroscope_geometry import AXES
from benchmarks.gyroscope_geometry import HOLDS
from benchmarks.gyroscope_geometry import QUARTERS
from benchmarks.gyroscope_geometry import name_face
from benchmarks.gyroscope_geometry import split_turns
from benchmarks.gyroscope_stage import Stage
from term_timer.bluetooth.annotations import EventDict
from term_timer.bluetooth.gyroscope import Quaternion
from term_timer.bluetooth.interface import BluetoothInterface
from term_timer.client.keyboard import Key
from term_timer.config import CubeDevice
from term_timer.constants import SECOND

# Between two samples of a GAN i4
SAMPLE: Final = 0.09

# Seconds of a quarter turn of the cube, and of a face
QUARTER: Final[dict[str, float]] = {'slow': 2.2, 'normal': 0.6, 'fast': 0.2}
FACE: Final = 0.12

# Mistakes of the simulated session: by cue, then by attempt
FAULTS: Final[dict[str, dict[int, str]]] = {
    'T-turn': {0: 'nothing'},
    'A-table': {0: 'move'},
    'B-x-normal': {0: 'other'},
    "B-z'-slow": {0: 'lost'},
    'C-x-y': {0: 'half'},
    'D-plain-2': {0: 'move'},
    'D-turned-1': {0: 'other', 1: 'lost'},
    'E-UF': {0: 'move'},
    'F-flip-2': {0: 'nothing', 1: 'nothing', 2: 'nothing'},
    'G-3': {0: 'lost'},
}


def slerp(rotation: Quaternion, share: float) -> Quaternion:
    """
    Take a share of a rotation.

    Args:
        rotation: The rotation.
        share: From 0 to 1.

    Returns:
        The rotation begun.

    """
    if rotation.w < 0:
        rotation = Quaternion(
            -rotation.w, -rotation.x, -rotation.y, -rotation.z,
        )
    axis, angle = rotation.to_axis_angle()

    return Quaternion.from_axis_angle(axis, angle * share)


class HandLink(BluetoothInterface):
    """The link with that cube, as a driver gives it."""

    scan_timeout = 0

    def __init__(
            self, queue: asyncio.Queue[list[EventDict] | None], hand: 'Hand',
    ) -> None:
        """
        Prepare the link.

        Args:
            queue: What the cube fills.
            hand: What holds the cube.

        """
        super().__init__(queue)
        self.hand = hand

    @override
    async def scan(self, *_: Any) -> Any:
        """
        Find the cube.

        Returns:
            Itself.

        """
        return self

    @property
    def address(self) -> str:
        """An address, as any device has."""
        return 'simulated'

    @override
    async def __aenter__(self, *_: Any, **__: Any) -> Self:
        """
        Connect.

        Returns:
            The link.

        """
        self.hand.link = self

        return self

    @override
    async def __aexit__(self, *_: object) -> None:
        """Let the cube go."""
        if self.hand.link is self:
            self.hand.link = None

    @override
    async def send_init_commands(self) -> None:
        """Ask the cube how it is."""
        self.say('hardware', hardware_name='Simulé', serial='secret')
        self.say('gyro-config', gyroscope_enabled=False, gyroscope_ready=True)
        self.say('facelets', facelets=self.hand.cube.state, serial=0)

    @override
    async def send_command(self, command: str) -> bool:
        """
        Take a command.

        Args:
            command: Its name.

        Returns:
            Whether it was understood.

        """
        if command == 'REQUEST_ENABLE_GYRO':
            self.hand.streaming = True
        elif command == 'REQUEST_FACELETS':
            self.say('facelets', facelets=self.hand.cube.state, serial=0)

        return True

    def say(self, name: str, **data: object) -> None:
        """
        Say something, as the drivers do.

        Args:
            name: The name of the event.
            data: What it carries.

        """
        event: Any = {
            'event': name, 'clock': self.hand.now(),
            'timestamp': datetime.now(tz=UTC), **data,
        }
        self.queue.put_nowait([event])


class Hand:
    """The hand of someone who does what they are told, or nearly."""

    def __init__(
            self, now: Callable[[], int],
            faults: dict[str, dict[int, str]] | None = None,
    ) -> None:
        """
        Take a cube, solved.

        Args:
            now: What gives the date.
            faults: The mistakes to make.

        """
        self.now = now
        self.faults = {
            name: dict(mistakes) for name, mistakes in (faults or {}).items()
        }
        self.random = Random(7)  # ruff: ignore[suspicious-non-cryptographic-random-usage]
        self.link: HandLink | None = None
        self.streaming = False
        self.cube = VCube()
        self.moves: list[str] = []
        self.serial = 0

        # How the room is turned for the sensor, then how the cube is held
        self.room = Quaternion.from_axis_angle(AXES['y'], 1.1)
        self.pose = HOLDS[HOME]

    def connect(
            self, queue: asyncio.Queue[list[EventDict] | None],
    ) -> HandLink:
        """
        Build a link with the cube.

        Args:
            queue: What it fills.

        Returns:
            The link.

        """
        return HandLink(queue, self)

    async def live(self, conductor: Conductor) -> None:
        """
        Do what the session asks for, until it is over.

        Args:
            conductor: The session.

        """
        sampling = asyncio.create_task(self.sample())
        former = None
        try:
            while True:
                moment = conductor.moment
                if moment is not former:
                    former = moment
                    await self.obey(conductor)
                await asyncio.sleep(0.02)
        finally:
            sampling.cancel()

    async def sample(self) -> None:
        """Tell how the cube is turned, again and again."""
        while True:
            await asyncio.sleep(SAMPLE * self.random.uniform(0.7, 1.5))
            if self.link is None or not self.streaming:
                continue
            tremor = Quaternion.from_axis_angle(
                AXES[self.random.choice('xyz')],
                math.radians(self.random.gauss(0, 0.5)),
            )
            seen = self.room.multiply(tremor).multiply(self.pose).normalize()
            self.link.say(
                'gyro', quaternion=seen.to_dict(),
                velocity={'x': 0, 'y': 0, 'z': 0},
            )

    async def obey(self, conductor: Conductor) -> None:
        """
        Do what the current phase asks for.

        Args:
            conductor: The session.

        """
        phase, cue, attempt, scramble = conductor.moment
        if cue is None:
            return

        await asyncio.sleep(0.25)
        # Made once: a cue cut by a loss is still at the same attempt
        fault = ''
        if phase == 'do':
            fault = self.faults.get(cue.id, {}).pop(attempt, '')
        if phase in {'read', 'back'}:
            await self.hold(cue.start if phase == 'read' else HOME)
        elif phase == 'scramble':
            await self.hold(HOME)
            await self.scramble(scramble)
        elif phase == 'do' and cue.kind == 'solve':
            await self.solve(fault)
        elif phase == 'do':
            await self.perform(cue, fault)

    async def hold(self, hold: str) -> None:
        """
        Take a hold, never perfectly.

        Args:
            hold: The hold.

        """
        wanted = Quaternion.from_axis_angle(
            AXES[self.random.choice('xyz')],
            math.radians(self.random.gauss(0, 5)),
        ).multiply(HOLDS[hold])
        await self.turn(
            wanted.multiply(self.pose.conjugate()).normalize(), 0.5,
        )

    async def turn(self, rotation: Quaternion, seconds: float) -> None:
        """
        Turn the whole cube.

        Args:
            rotation: The rotation, as it is seen from outside.
            seconds: How long it takes.

        """
        start = self.pose
        steps = max(1, round(seconds / 0.02))
        for step in range(1, steps + 1):
            self.pose = slerp(rotation, step / steps).multiply(
                start,
            ).normalize()
            await asyncio.sleep(seconds / steps)

    def face(self, move: str) -> None:
        """
        Turn a face.

        Args:
            move: A quarter turn, as the cube names it.

        """
        self.cube.rotate(move)
        self.moves.append(move)
        self.serial += 1
        if self.link is not None:
            self.link.say('move', move=move, serial=self.serial)

    async def perform(self, cue: Cue, fault: str) -> None:
        """
        Do a cue.

        Args:
            cue: The cue.
            fault: The mistake to make.

        """
        if fault == 'nothing':
            return
        if fault == 'move':
            self.face('R')
        if fault == 'other':
            await self.turn(QUARTERS["y'"], 0.5)
            return
        if fault == 'lost':
            self.lose()
            return

        if cue.kind == 'place':
            await self.place(cue)
            return

        turns = list(split_turns(cue.algorithm, cue.start))
        if fault == 'half':
            turns = turns[:len(turns) // 2]
        seconds = QUARTER[cue.pace or 'normal']
        for faces, rotations in turns:
            for face in faces:
                self.face(face)
                await asyncio.sleep(FACE)
            for rotation in rotations:
                pause = seconds if not faces else FACE
                aim = QUARTERS[rotation]
                await self.turn(
                    slerp(aim, self.random.uniform(0.92, 1.08)), pause,
                )

    async def place(self, cue: Cue) -> None:
        """
        Put the cube down, and take it back.

        Args:
            cue: What tells where it goes.

        """
        if cue.front_free:
            await self.turn(QUARTERS["y'"], 1.5)
            # Whoever holds it turned with it
            self.room = self.room.multiply(QUARTERS["y'"]).normalize()
            self.pose = QUARTERS['y'].multiply(self.pose).normalize()
            return

        angle = math.pi if cue.angle > 90 else math.pi / 4
        axis = AXES['z' if cue.angle > 90 else 'y']
        away = Quaternion.from_axis_angle(axis, angle)
        await self.turn(away, 1.0)
        await asyncio.sleep(1.5)
        await self.turn(away.conjugate(), 1.0)

    def lose(self) -> None:
        """Take the cube out of reach."""
        if self.link is not None:
            self.link.say('disconnect')
            self.link = None
            self.streaming = False

    async def undo(self) -> None:
        """Solve the cube, the way back being the solution."""
        moves, self.moves = self.moves, []
        for move in reversed(moves):
            self.face(str(parse_moves(move)[0].inverted))
            await asyncio.sleep(FACE)
        self.moves = []

    async def scramble(self, moves: str) -> None:
        """
        Scramble the cube, a wrong move being taken back.

        Args:
            moves: The scramble, nothing when the cube is to be solved.

        """
        if not moves:
            await self.undo()
            return
        self.face('R')
        await asyncio.sleep(0.5)
        self.face("R'")
        self.moves = []
        for move in moves.split():
            face = name_face(HOME, move)
            for _ in range(2 if face.endswith('2') else 1):
                self.face(face.removesuffix('2'))
                await asyncio.sleep(FACE)

    async def solve(self, fault: str) -> None:
        """
        Solve the cube, another face in front.

        Args:
            fault: The mistake to make.

        """
        await self.turn(QUARTERS['y'], 0.5)
        if fault == 'lost':
            self.lose()
            return
        await self.undo()


class SimulatedSelector(selectors.DefaultSelector):
    """What never waits, and tells how long it should have."""

    def __init__(self) -> None:
        """Start at the first second."""
        super().__init__()
        self.time = 1.0

    @override
    def select(
            self, timeout: float | None = None,
    ) -> list[tuple[selectors.SelectorKey, int]]:
        """
        Let the time jump to what comes next.

        Args:
            timeout: How long to wait, in seconds.

        Returns:
            What is ready already.

        """
        ready = super().select(0)
        if not ready and timeout:
            self.time += timeout

        return ready


class SimulatedLoop(asyncio.SelectorEventLoop):
    """A loop whose hours last what their work costs."""

    def __init__(self) -> None:
        """Start its clock."""
        self.clock = SimulatedSelector()
        super().__init__(self.clock)

    @override
    def time(self) -> float:
        """
        Give the date.

        Returns:
            Seconds, simulated.

        """
        return self.clock.time

    def now(self) -> int:
        """
        Give the date the way the clocks of the cubes do.

        Returns:
            Nanoseconds, simulated.

        """
        return round(self.clock.time * SECOND)


async def answer(conductor: Conductor) -> None:
    """
    Press the keys of the session, as they are asked for.

    Args:
        conductor: The session.

    """
    reviewed = False
    while True:
        await asyncio.sleep(0.5)
        if conductor.moment.phase == 'pause':
            conductor.press(Key(' ', 0))
        elif conductor.moment.phase == 'end':
            conductor.press(Key(' ' if reviewed else 'o', 0))
            reviewed = True


def simulate(
        path: Path, faults: dict[str, dict[int, str]] | None = None,
        *, seconds: float = 7200.0,
) -> Recorder:
    """
    Go through the whole session, a simulated hand answering.

    Args:
        path: The file to write.
        faults: The mistakes to make.
        seconds: When to stop it all, as a program killed would.

    Returns:
        The recording.

    """
    loop = SimulatedLoop()
    recorder = Recorder(path, loop.now)
    hand = Hand(loop.now, FAULTS if faults is None else faults)
    conductor = Conductor(
        recorder,
        Stage(Console(file=io.StringIO(), width=100, height=40), whole=False),
        CubeLink(recorder, hand.connect, CubeDevice()),
        sounds=False,
    )

    async def play() -> None:
        """Play the session, the hand and the keys together."""
        others = [
            asyncio.create_task(hand.live(conductor)),
            asyncio.create_task(answer(conductor)),
        ]
        blocks = BLOCKS if recorder.resumed else (TRIAL, *BLOCKS)
        try:
            async with asyncio.timeout(seconds):
                await conductor.session(blocks)
        except TimeoutError:
            pass
        finally:
            for other in others:
                other.cancel()
            await asyncio.gather(*others, return_exceptions=True)

    try:
        loop.run_until_complete(play())
    finally:
        loop.close()
        recorder.file.close()

    return recorder
