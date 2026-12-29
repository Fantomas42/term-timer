"""
How well the gyroscope is followed, on the recorded session and the logs.

    python -m benchmarks.gyroscope_holds              # Corpus, then logs
    python -m benchmarks.gyroscope_holds --reserved   # What tunes nothing
    python -m benchmarks.gyroscope_holds --threshold 60
    python -m benchmarks.gyroscope_holds SESSION.jsonl LOG…

In a session every rotation asked for is known: those found, missed and made
up are counted, slices included, and whether the hold is the right one once
the cue is over. A log only has the gravity: it tells how long the face said
to be above is not the one that is, the cube being calm.

The detector goes through a whole session as it would for real, without
being told where a cue starts. A setting is never chosen on the reserved
cues: they are left out, unless they are asked for alone.
"""
# ruff: file-ignore[print]
import argparse
import itertools
import json
import math
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from typing import ClassVar
from typing import Final
from typing import NamedTuple
from typing import Protocol

from benchmarks.gyroscope_capture import CORPUS
from benchmarks.gyroscope_cues import HOME
from benchmarks.gyroscope_geometry import AXES
from benchmarks.gyroscope_geometry import FACE_VECTORS
from benchmarks.gyroscope_geometry import HOLDS
from benchmarks.gyroscope_geometry import expected_rotations
from benchmarks.gyroscope_geometry import find_up
from benchmarks.gyroscope_geometry import held_after
from benchmarks.gyroscope_geometry import measure_angle
from benchmarks.gyroscope_geometry import turn_vector
from term_timer.bluetooth.gyroscope import HoldTracker
from term_timer.bluetooth.gyroscope import Quaternion
from term_timer.config import ROTATION_THRESHOLD
from term_timer.constants import LOGGING_DIRECTORY
from term_timer.constants import SECOND

# Degrees between two samples, and from the vertical, of a calm cube
CALM_STEP: Final = 6.0
CALM_TILT: Final = 25.0

FEWEST_SAMPLES: Final = 100

# The first cue of all: moves done in the usual hold, like a scramble
LEARNT: Final = 'T-moves'

# Day from which the logs have the quaternions in the frame of the cube
CANONICAL_DAY: Final = '2026-09-07'

DRIVER_RE: Final = re.compile(r'Using (\w+) driver')

GYRO_RE: Final = re.compile(r'Event GYRO clock=(\d+) quaternion=(\S+)')

BASIS: Final = Quaternion.from_axis_angle((1.0, 0.0, 0.0), -math.pi / 2)


class Detector(Protocol):
    """What is judged."""

    @property
    def hold(self) -> str:
        """How it says the cube is held."""

    @property
    def above(self) -> str:
        """The face it says to be above, whatever hold it started from."""

    def feed(self, quaternion: Quaternion, clock: int) -> list[str]:
        """
        Take a sample.

        Args:
            quaternion: The orientation of the cube.
            clock: Its date.

        Returns:
            The quarter turns found, as whoever holds the cube sees them.

        """

    def anchor(self) -> None:
        """Learn that the cube is held the usual way, a scramble proving it."""


class FormerDetector:
    """
    The detector of before the holds, kept to compare with.

    It summed rotations, measured from wherever the last one was noticed.
    """

    THRESHOLD: Final = 75.0

    def __init__(self) -> None:
        """Start, the first sample being taken for the usual hold."""
        self.hold = HOME
        self.first: Quaternion | None = None
        self.last = HOLDS['UF']

    @property
    def above(self) -> str:
        """The face said to be above: where the first sample led."""
        return find_up(
            (self.first or HOLDS[HOME]).multiply(
                HOLDS[HOME].conjugate(),
            ).multiply(HOLDS[self.hold]),
        )

    def feed(self, quaternion: Quaternion, clock: int) -> list[str]:  # ruff: ignore[unused-method-parameter]
        """
        Take a sample.

        Args:
            quaternion: The orientation of the cube.
            clock: Its date.

        Returns:
            The quarter turns found, as whoever holds the cube sees them.

        """
        self.first = self.first or quaternion
        current = self.first.conjugate().multiply(quaternion).normalize()
        axis, turned = current.multiply(
            self.last.conjugate(),
        ).normalize().to_axis_angle()
        angle = math.degrees(turned)
        if angle < self.THRESHOLD:
            return []

        self.last = current
        # Told in the frame the cube had at first, which nothing turns
        seen = turn_vector(HOLDS[HOME], axis)
        index = max(range(3), key=lambda place: abs(seen[place]))
        move = 'xyz'[index] + ("'" if seen[index] > 0 else '')
        rotations = [move] * (2 if abs(angle - 180) < 30 else 1)
        self.hold = held_after(' '.join(rotations), self.hold)

        return rotations

    def anchor(self) -> None:
        """Learn nothing: it had no way to."""


class HoldDetector:
    """The holds, as they are followed since."""

    # Degrees over which a cube is in another hold
    threshold: ClassVar[float] = ROTATION_THRESHOLD

    def __init__(self) -> None:
        """Start, before the first sample."""
        self.tracker = HoldTracker(HOME, self.threshold)

    @property
    def hold(self) -> str:
        """How it says the cube is held."""
        return self.tracker.hold

    @property
    def above(self) -> str:
        """The face it says to be above."""
        return self.hold[0]

    def feed(self, quaternion: Quaternion, clock: int) -> list[str]:
        """
        Take a sample.

        Args:
            quaternion: The orientation of the cube.
            clock: Its date.

        Returns:
            The quarter turns found, as whoever holds the cube sees them.

        """
        return [
            show_rotation(rotation.move)
            for rotation in self.tracker.take(quaternion.to_dict(), clock)
        ]

    def anchor(self) -> None:
        """Learn that the cube is held the usual way."""
        self.tracker.anchor(HOME)


def show_rotation(move: str) -> str:
    """
    Name a rotation as whoever holds the cube does.

    Args:
        move: A quarter turn, in the frame of a cube held the usual way.

    Returns:
        The same one, for them.

    """
    seen = turn_vector(HOLDS[HOME], AXES[move[0]])
    name = max(AXES, key=lambda axis: abs(seen['xyz'.index(axis)]))
    turned = move.endswith("'") != (seen['xyz'.index(name)] < 0)

    return name + ("'" if turned else '')


DETECTORS: Final[dict[str, type[Detector]]] = {
    'former': FormerDetector, 'holds': HoldDetector,
}


class Score(NamedTuple):
    """What a detector is worth on some cues."""

    asked: int = 0
    found: int = 0
    made_up: int = 0
    cues: int = 0
    exact: int = 0
    # Cues begun, then ended, in the hold it says
    begun: int = 0
    ended: int = 0

    def add(self, other: 'Score') -> 'Score':
        """
        Add another score.

        Args:
            other: The other one.

        Returns:
            Both of them.

        """
        return Score(*(
            one + two for one, two in zip(self, other, strict=True)
        ))


def count_common(first: list[str], second: list[str]) -> int:
    """
    Count what two series have in common, in the same order.

    Args:
        first: A series.
        second: Another one.

    Returns:
        The length of their longest common subsequence.

    """
    row = [0] * (len(second) + 1)
    for one in first:
        former = row[:]
        for index, two in enumerate(second, 1):
            row[index] = (
                former[index - 1] + 1 if one == two
                else max(former[index], row[index - 1])
            )

    return row[-1]


def compare(rotations: list[list[str]], found: list[str]) -> tuple[int, int]:
    """
    Compare the rotations asked for with those found.

    Args:
        rotations: The quarter turns of each one asked for.
        found: The quarter turns found.

    Returns:
        How many were found, a half turn being right either way, and how
        many quarter turns were asked for.

    """
    ways = [
        [turns, [turns[0][0] + ('' if "'" in turns[0] else "'")] * 2]
        if len(turns) == 2 and turns[0] == turns[1] else [turns]
        for turns in rotations
    ]

    return max(
        count_common(list(itertools.chain(*way)), found)
        for way in itertools.product(*ways)
    ), sum(map(len, rotations))


def read_session(path: Path) -> list[dict[str, Any]]:
    """
    Read a recorded session.

    Args:
        path: Its file.

    Returns:
        Its lines, the last one left out when it is cut.

    """
    entries = []
    for line in path.read_text('utf-8').splitlines():
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue

    return entries


def keep_results(
        entries: list[dict[str, Any]], *, reserved: bool,
) -> set[int]:
    """
    Tell the results that count.

    That is the last one of each cue, when it went well. The trial does not
    count, nor what is done freely, a solve for one: nobody knows how the
    cube was turned meanwhile.

    Args:
        entries: The session.
        reserved: Whether to keep the cues put aside, and them only.

    Returns:
        Their places in the session.

    """
    kept: dict[str, int] = {}
    cue: dict[str, Any] = {}
    for index, entry in enumerate(entries):
        if entry['event'] == 'cue':
            cue = entry
        elif entry['event'] == 'redo':
            kept.pop(entry['id'], None)
        elif (
                entry['event'] == 'result'
                and entry['good']
                and cue['block'] != 'essai'
                and cue['kind'] in {'turn', 'still'}
                and cue['reserved'] == reserved
        ):
            kept[entry['id']] = index

    return set(kept.values())


def judge_session(
        entries: list[dict[str, Any]], build: type[Detector], *,
        reserved: bool,
) -> dict[str, Score]:
    """
    Judge a detector on a recorded session.

    Args:
        entries: The session.
        build: The detector.
        reserved: Whether to judge it on the cues kept aside, and on them
            only.

    Returns:
        A score by block.

    """
    kept = keep_results(entries, reserved=reserved)
    scores: dict[str, Score] = {}
    detector = build()
    cue: dict[str, Any] = {}
    found: list[str] = []
    begun, doing = '', False

    for index, entry in enumerate(entries):
        event = entry['event']
        if event == 'link' and entry['connected']:
            detector = build()
        elif event == 'gyro':
            turns = detector.feed(
                Quaternion.from_dict_raw(entry['quaternion']).normalize(),
                entry['clock'],
            )
            if doing:
                found += turns
        elif event == 'cue':
            cue, doing = entry, False
        elif event == 'phase' and entry['phase'] == 'do':
            found, begun, doing = [], detector.hold, True
        elif event == 'result':
            doing = False
            if entry['id'] == LEARNT:
                detector.anchor()
            if index in kept:
                score = judge_cue(cue, begun, detector.hold, found)
                scores[cue['block']] = scores.get(
                    cue['block'], Score(),
                ).add(score)

    return scores


def judge_cue(
        cue: dict[str, Any], begun: str, ended: str, found: list[str],
) -> Score:
    """
    Judge what was found during a cue.

    Args:
        cue: The cue.
        begun: The hold the detector said before it.
        ended: The one it said after.
        found: The quarter turns found.

    Returns:
        The score.

    """
    rotations = expected_rotations(cue['algorithm'], cue['start'])
    right, asked = compare(rotations, found)

    return Score(
        asked, right, len(found) - right, 1,
        int(right == asked == len(found)),
        int(begun == cue['start']),
        int(ended == held_after(cue['algorithm'], cue['start'])),
    )


def read_log(path: Path) -> Iterator[tuple[str, list[tuple[int, Quaternion]]]]:
    """
    Read the samples of a log.

    Args:
        path: The log.

    Yields:
        The driver and the samples of each connection having enough.

    """
    canonical = path.stem[-10:] > CANONICAL_DAY
    driver = ''
    samples: list[tuple[int, Quaternion]] = []
    with path.open(encoding='utf-8', errors='replace') as lines:
        for line in lines:
            if found := DRIVER_RE.search(line):
                if len(samples) >= FEWEST_SAMPLES:
                    yield driver, samples
                driver, samples = found[1], []
            elif found := GYRO_RE.search(line):
                values = [float(value) for value in found[2].split(',')]
                quaternion = Quaternion(*values)
                if not canonical:
                    x, y, z, w = values
                    quaternion = BASIS.multiply(
                        Quaternion(w, x, y, z),
                    ).multiply(BASIS.conjugate())
                samples.append((int(found[1]), quaternion.normalize()))
    if len(samples) >= FEWEST_SAMPLES:
        yield driver, samples


def judge_log(
        samples: list[tuple[int, Quaternion]], build: type[Detector],
) -> tuple[int, float, float]:
    """
    Judge a detector on the samples of a connection.

    Args:
        samples: The dates and the orientations.
        build: The detector.

    Returns:
        How many quarter turns it found, for how many seconds the cube was
        calm, and for how many of them it was wrong about the face above.

    """
    detector = build()
    count = 0
    calm = wrong = 0.0
    former_clock, former = samples[0]
    for clock, quaternion in samples:
        count += len(detector.feed(quaternion, clock))
        face, tilt = measure_tilt(quaternion)
        if (
                measure_angle(former, quaternion) < CALM_STEP
                and tilt < CALM_TILT
        ):
            step = min((clock - former_clock) / SECOND, 1.0)
            calm += step
            wrong += step * (face != detector.above)
        former_clock, former = clock, quaternion

    return count, calm, wrong


def measure_tilt(quaternion: Quaternion) -> tuple[str, float]:
    """
    Tell how upright a cube is.

    Args:
        quaternion: Its orientation.

    Returns:
        The face above, and its angle from the vertical, in degrees.

    """
    face = find_up(quaternion)
    height = turn_vector(quaternion, FACE_VECTORS[face])[1]

    return face, math.degrees(math.acos(min(1.0, height)))


def share(part: float, whole: float) -> str:
    """
    Spell a share.

    Args:
        part: The part.
        whole: The whole.

    Returns:
        A percentage, or a dash when there is nothing.

    """
    return f'{ part / whole:4.0%}' if whole else '   -'


def show_session(
        name: str, scores: dict[str, Score],
) -> None:
    """
    Tell the scores of a detector on a session.

    Args:
        name: The detector.
        scores: Its scores, by block.

    """
    print(f'\n{ name }')
    print('block  cues exact  found missed made up  begun ended right')
    total = Score()
    for block, score in (*sorted(scores.items()), ('all', None)):
        line = score or total
        total = total.add(score) if score else total
        print(
            f'{ block:5}{ line.cues:6}  { share(line.exact, line.cues) }'
            f'   { share(line.found, line.asked) }'
            f'{ line.asked - line.found:7}{ line.made_up:8}'
            f'   { share(line.begun, line.cues) }'
            f'  { share(line.ended, line.cues) }',
        )


def show_logs(name: str, build: type[Detector], paths: list[Path]) -> int:
    """
    Tell what a detector makes of the logs, the longest sessions first.

    Args:
        name: The detector.
        build: The same one.
        paths: The logs.

    Returns:
        How many connections were read.

    """
    print(f'\n{ name }, wrong about the face above, the cube being calm')
    judged = [
        (calm, wrong, count, driver, path.name)
        for path in paths for driver, samples in read_log(path)
        for count, calm, wrong in (judge_log(samples, build),)
    ]
    for calm, wrong, count, driver, file in sorted(judged, reverse=True)[:12]:
        print(
            f'{ share(wrong, calm) } of { calm:5.0f} s  { count:4} turns  '
            f'{ driver:20}{ file }',
        )
    for driver in sorted({line[3] for line in judged}):
        lines = [line for line in judged if line[3] == driver]
        calm, wrong = sum(line[0] for line in lines), sum(
            line[1] for line in lines
        )
        print(
            f'{ share(wrong, calm) } of { calm:5.0f} s, '
            f'{ len(lines) } connections: { driver }',
        )

    return len(judged)


def main(arguments: list[str]) -> int:
    """
    Judge the detectors.

    Args:
        arguments: What follows the name of the program.

    Returns:
        The exit code, 1 when there was nothing to read.

    """
    parser = argparse.ArgumentParser(
        prog='python -m benchmarks.gyroscope_holds',
    )
    parser.add_argument('paths', nargs='*', type=Path)
    parser.add_argument('--reserved', action='store_true')
    parser.add_argument(
        '--threshold', type=float, default=ROTATION_THRESHOLD,
    )
    options = parser.parse_args(arguments)
    HoldDetector.threshold = options.threshold
    paths = options.paths or [
        *([CORPUS] if CORPUS.exists() else []),
        *sorted(LOGGING_DIRECTORY.glob('term-timer-*.log')),
    ]
    logs = [path for path in paths if path.suffix != '.jsonl']

    count = 0
    for name, build in DETECTORS.items():
        for path in paths:
            if path.suffix == '.jsonl':
                scores = judge_session(
                    read_session(path), build, reserved=options.reserved,
                )
                count += len(scores)
                show_session(f'{ name }, { path.name }', scores)
        if logs and not options.reserved:
            count += show_logs(name, build, logs)

    return 0 if count else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
