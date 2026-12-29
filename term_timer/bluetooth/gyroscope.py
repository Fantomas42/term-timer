"""How a smart cube is held, followed in the samples of its gyroscope."""
import itertools
import logging
import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Final
from typing import NamedTuple

from cubing_algs.annotations import CubeOrientation
from cubing_algs.constants import ORIENTATION_FACE_MOVES

from term_timer.bluetooth.annotations import QuaternionDict
from term_timer.config import CUBE_ORIENTATION
from term_timer.config import ROTATION_THRESHOLD
from term_timer.constants import SECOND

logger = logging.getLogger(__name__)

Vector = tuple[float, float, float]

# Quaternion math constants for rotation detection
QUATERNION_EPSILON: Final = 1e-10
NO_ROTATION_THRESHOLD: Final = 0.9999

# The frame of the cube, and the one of whoever holds it
FACE_VECTORS: Final[dict[str, Vector]] = {
    'U': (0.0, 1.0, 0.0), 'D': (0.0, -1.0, 0.0),
    'R': (1.0, 0.0, 0.0), 'L': (-1.0, 0.0, 0.0),
    'F': (0.0, 0.0, 1.0), 'B': (0.0, 0.0, -1.0),
}

# Degrees per second under which a cube is calm
CALM_SPEED: Final = 60.0
# Degrees from the vertical over which a calm cube tells nothing
CALM_TILT: Final = 30.0
# Seconds the front of a calm cube takes to be followed
YAW_SETTLING: Final = 2.0
# Degrees over which a cube is nearer to another front
HALF_QUARTER: Final = 45.0


@dataclass(slots=True)
class Quaternion:
    """
    Represents a quaternion for 3D rotation calculations.

    A quaternion is a mathematical construct used to represent rotations in
    3D space. It consists of four components: a scalar part (w) and a
    vector part (x, y, z).

    Attributes:
        w: Scalar component of the quaternion.
        x: X component of the vector part.
        y: Y component of the vector part.
        z: Z component of the vector part.

    """

    w: float
    x: float
    y: float
    z: float

    @classmethod
    def from_dict_raw(cls, q: QuaternionDict) -> 'Quaternion':
        """
        Create a quaternion from a dictionary.

        Args:
            q: Dictionary containing quaternion components with keys 'w',
                'x', 'y', 'z'.

        Returns:
            Quaternion instance with components from the input dictionary.

        """
        return cls(w=q['w'], x=q['x'], y=q['y'], z=q['z'])

    @classmethod
    def from_axis_angle(
            cls,
            axis: tuple[float, float, float],
            angle: float) -> 'Quaternion':
        """
        Build a unit quaternion rotating by `angle` radians around `axis`.

        Args:
            axis: Unit vector the rotation turns around.
            angle: Rotation angle, in radians.

        Returns:
            Quaternion instance representing that rotation.

        """
        half = angle / 2
        s = math.sin(half)
        ax, ay, az = axis

        return cls(w=math.cos(half), x=ax * s, y=ay * s, z=az * s)

    def to_dict(self) -> QuaternionDict:
        """
        Export this quaternion as a dictionary.

        Returns:
            Dictionary containing the quaternion components, keyed 'w',
            'x', 'y', 'z'.

        """
        return {'w': self.w, 'x': self.x, 'y': self.y, 'z': self.z}

    def conjugate(self) -> 'Quaternion':
        """
        Compute the conjugate of this quaternion.

        The conjugate of a quaternion (w, x, y, z) is (w, -x, -y, -z).
        For unit quaternions, the conjugate represents the inverse rotation.

        Returns:
            New Quaternion instance representing the conjugate.

        """
        return Quaternion(self.w, -self.x, -self.y, -self.z)

    def multiply(self, other: 'Quaternion') -> 'Quaternion':
        """
        Multiply this quaternion with another quaternion.

        Quaternion multiplication combines two rotations. The operation is
        non-commutative, meaning order matters.

        Args:
            other: The quaternion to multiply with.

        Returns:
            New Quaternion representing the combined rotation.

        """
        w = (
            self.w * other.w
            - self.x * other.x
            - self.y * other.y
            - self.z * other.z
        )
        x = (
            self.w * other.x
            + self.x * other.w
            + self.y * other.z
            - self.z * other.y
        )
        y = (
            self.w * other.y
            - self.x * other.z
            + self.y * other.w
            + self.z * other.x
        )
        z = (
            self.w * other.z
            + self.x * other.y
            - self.y * other.x
            + self.z * other.w
        )
        return Quaternion(w, x, y, z)

    def normalize(self) -> 'Quaternion':
        """
        Normalize this quaternion to unit length.

        A normalized quaternion has a magnitude of 1 and represents a pure
        rotation without scaling. If the magnitude is near zero, returns
        the identity quaternion.

        Returns:
            New Quaternion with unit length, or identity if magnitude is
            near zero.

        """
        norm = math.sqrt(self.w**2 + self.x**2 + self.y**2 + self.z**2)
        if norm < QUATERNION_EPSILON:
            return Quaternion(1.0, 0.0, 0.0, 0.0)
        inv_norm = 1.0 / norm
        return Quaternion(
            self.w * inv_norm,
            self.x * inv_norm,
            self.y * inv_norm,
            self.z * inv_norm,
        )

    def to_axis_angle(self) -> tuple[tuple[float, float, float], float]:
        """
        Convert quaternion to axis-angle representation.

        Assumes the quaternion is already normalized (unit length). Callers
        must normalize before calling this method.

        The axis-angle representation expresses a rotation as a unit vector
        (the axis) and an angle of rotation around that axis.

        Returns:
            Tuple containing the rotation axis as (x, y, z) and the rotation
            angle in radians. Returns ((1.0, 0.0, 0.0), 0.0) for negligible
            rotations.

        """
        # Handle the case where w is very close to 1 (no rotation)
        if abs(self.w) > NO_ROTATION_THRESHOLD:
            return ((1.0, 0.0, 0.0), 0.0)

        # Calculate angle
        angle = 2 * math.acos(max(-1.0, min(1.0, self.w)))

        # Calculate axis
        s = math.sqrt(1 - self.w * self.w)
        if s < QUATERNION_EPSILON:
            return ((1.0, 0.0, 0.0), 0.0)

        axis = (self.x / s, self.y / s, self.z / s)
        return (axis, angle)

    def turn(self, vector: Vector) -> Vector:
        """
        Turn a vector.

        Args:
            vector: What this rotation turns.

        Returns:
            The vector, turned.

        """
        turned = self.multiply(
            Quaternion(0.0, *vector),
        ).multiply(self.conjugate())

        return turned.x, turned.y, turned.z

    def angle_to(self, other: 'Quaternion') -> float:
        """
        Measure how far another orientation is.

        Args:
            other: The other one, a unit quaternion like this one.

        Returns:
            The angle between them, in degrees, from 0 to 180.

        """
        shared = abs(
            self.w * other.w + self.x * other.x
            + self.y * other.y + self.z * other.z,
        )

        return 2 * math.degrees(math.acos(min(1.0, shared)))

    def halfway(self, other: 'Quaternion') -> 'Quaternion':
        """
        Find what lies between this orientation and another one.

        Args:
            other: The other one.

        Returns:
            The orientation at the same angle from both.

        """
        shared = (
            self.w * other.w + self.x * other.x
            + self.y * other.y + self.z * other.z
        )
        sign = math.copysign(1.0, shared)

        return Quaternion(
            self.w + sign * other.w, self.x + sign * other.x,
            self.y + sign * other.y, self.z + sign * other.z,
        ).normalize()

    def find_yaw(self) -> float:
        """
        Find how far this rotation turns around the vertical.

        Returns:
            The angle, in degrees, from -180 to 180.

        """
        angle = 2 * math.degrees(math.atan2(self.y, self.w))

        return (angle + 180) % 360 - 180

    def find_tilt(self) -> float:
        """
        Find how far this rotation takes the vertical.

        Returns:
            The angle, in degrees, from 0 to 180.

        """
        height = self.turn(FACE_VECTORS['U'])[1]

        return math.degrees(math.acos(max(-1.0, min(1.0, height))))

    def find_face(self, direction: Vector) -> str:
        """
        Find the face of a cube so oriented looking the most in a direction.

        Args:
            direction: The direction, a unit vector.

        Returns:
            The name of the face.

        """
        seen = self.conjugate().turn(direction)

        return max(FACE_VECTORS, key=lambda face: sum(
            one * other for one, other in zip(
                seen, FACE_VECTORS[face], strict=True,
            )
        ))

    def find_hold(self) -> str:
        """
        Name how a cube so oriented is held.

        Returns:
            The faces above and in front.

        """
        return (
            self.find_face(FACE_VECTORS['U'])
            + self.find_face(FACE_VECTORS['F'])
        )

    def find_nearest(self) -> str:
        """
        Find the hold the nearest to a cube so oriented.

        A tilted cube has a nearest hold, when its faces above and in front
        may be told of none.

        Returns:
            The faces above and in front.

        """
        return max(HOLDS, key=lambda name: abs(
            self.w * HOLDS[name].w + self.x * HOLDS[name].x
            + self.y * HOLDS[name].y + self.z * HOLDS[name].z,
        ))


# Quarter turns of the whole cube, as whoever holds it sees them
QUARTERS: Final[dict[str, Quaternion]] = {
    f'{ axis }{ suffix }': Quaternion.from_axis_angle(
        FACE_VECTORS[face], angle,
    )
    for axis, face in (('x', 'R'), ('y', 'U'), ('z', 'F'))
    for suffix, angle in (('', -math.pi / 2), ("'", math.pi / 2))
}


def orient(moves: str) -> Quaternion:
    """
    Turn a cube held in `UF`.

    Args:
        moves: The rotations, for whoever holds it.

    Returns:
        How it is then.

    """
    quaternion = Quaternion(1.0, 0.0, 0.0, 0.0)
    for move in moves.split():
        for _ in range(1 + move.endswith('2')):
            quaternion = QUARTERS[move.removesuffix('2')].multiply(quaternion)

    return quaternion.normalize()


# The 24 ways to hold a cube, by the faces above and in front
HOLDS: Final[dict[str, Quaternion]] = {
    hold: orient(moves) for hold, moves in ORIENTATION_FACE_MOVES.items()
}

DEFAULT_HOLD: Final = 'UF'


class Rotation(NamedTuple):
    """
    A quarter turn of the whole cube.

    It is spelled in the frame of the cube, like its moves: a `y` of a cube
    held in `DF` is a `y'`.
    """

    move: str
    # When the cube was halfway, on the clock of the samples
    clock: int


class HoldTracker:
    """
    Follows how a cube is held, one of the 24 holds.

    The hold is never a sum of rotations: each sample is compared with the
    24 of them, so that no mistake lasts. The gravity gives the face above.
    Nothing gives the one in front: the usual hold is supposed, until
    `anchor` tells the real one, then a calm cube is slowly followed.

    The quaternions are expected in the canonical frame of the cube (+X=R,
    +Y=U, +Z=F), the driver applying its `GYROSCOPE_BASIS`.

    Attributes:
        orientation: The usual hold, the frame of the rotations told.
        rotation_threshold: Degrees from its hold over which a cube is in
            another one. Under 54 it does nothing more: the nearest hold is
            always the one told.
        hold: The faces above and in front.
        sure: Whether the front was learnt, and not supposed.
        yaw: Degrees around the vertical between the sensor and whoever
            holds the cube.
        former: The last sample and its date.
        trail: The holds gone through since the last one told, and when.

    """

    def __init__(
            self,
            orientation: CubeOrientation = CUBE_ORIENTATION,
            rotation_threshold: float = ROTATION_THRESHOLD,
    ) -> None:
        """
        Start following a cube.

        Args:
            orientation: The usual hold.
            rotation_threshold: Degrees over which a cube is in another
                hold.

        """
        self.orientation: str = orientation or DEFAULT_HOLD
        self.rotation_threshold = rotation_threshold

        self.hold = self.orientation
        self.sure = False
        self.yaw = 0.0
        self.former: tuple[Quaternion, int] | None = None
        self.trail: list[tuple[str, int]] = []

    def take(
            self, quaternion: QuaternionDict, clock: int,
    ) -> list[Rotation]:
        """
        Take a sample of the gyroscope.

        Args:
            quaternion: The orientation of the cube.
            clock: Its date, in nanoseconds.

        Returns:
            The quarter turns found, in their order.

        """
        sample = Quaternion.from_dict_raw(quaternion).normalize()
        former, self.former = self.former, (sample, clock)
        if former is None:
            self.meet(sample)
            return []

        seen, before = self.see(sample), self.see(former[0])
        nearest = seen.find_nearest()
        last = self.trail[-1][0] if self.trail else self.hold
        if nearest == self.hold:
            self.trail.clear()
        elif nearest != last:
            share = find_crossing(before, seen, HOLDS[last], HOLDS[nearest])
            self.trail.append(
                (nearest, former[1] + round((clock - former[1]) * share)),
            )

        if (
                nearest != self.hold
                and seen.angle_to(HOLDS[self.hold]) >= self.rotation_threshold
        ):
            return self.turn_to(nearest, before.halfway(seen))

        self.settle(seen, before, clock - former[1])

        return []

    def anchor(self, orientation: CubeOrientation) -> bool:
        """
        Learn how the cube is held right now.

        Args:
            orientation: The hold, proven by the moves of a scramble for
                one.

        Returns:
            Whether it was believed: not when the gravity says another face
            is above, nor before the first sample.

        """
        if self.former is None:
            return False

        turned = self.former[0].multiply(HOLDS[orientation].conjugate())
        if turned.find_tilt() > HALF_QUARTER:
            logger.warning(
                'Hold %s refused, %s is above',
                orientation, self.former[0].find_face(FACE_VECTORS['U']),
            )
            return False

        # A hold known already keeps its front: the cube may be tilted by
        # the move being done, and a calm one tells it better
        if orientation != self.hold:
            self.yaw = turned.find_yaw()
        self.orientation = self.hold = orientation
        self.sure = True
        self.trail.clear()

        return True

    def see(self, sample: Quaternion) -> Quaternion:
        """
        See a sample as whoever holds the cube does.

        Args:
            sample: The orientation, for the sensor.

        Returns:
            The orientation, for them.

        """
        return Quaternion.from_axis_angle(
            FACE_VECTORS['U'], -math.radians(self.yaw),
        ).multiply(sample)

    def meet(self, sample: Quaternion) -> None:
        """
        Suppose how the cube is held at first.

        Args:
            sample: The first sample.

        """
        above = sample.find_face(FACE_VECTORS['U'])
        usual = HOLDS[self.orientation]
        # The front stays the usual one when several are as near
        self.hold = min(
            (hold for hold in HOLDS if hold[0] == above),
            key=lambda hold: (
                round(usual.angle_to(HOLDS[hold])),
                hold[1] != self.orientation[1],
            ),
        )
        self.yaw = sample.multiply(HOLDS[self.hold].conjugate()).find_yaw()

    def settle(
            self, seen: Quaternion, before: Quaternion, elapsed: int,
    ) -> None:
        """
        Follow the front of a calm cube, slowly.

        Args:
            seen: The sample, for whoever holds the cube.
            before: The former one.
            elapsed: The time between them.

        """
        seconds = elapsed / SECOND
        if before.angle_to(seen) > CALM_SPEED * seconds:
            return

        away = seen.multiply(HOLDS[self.hold].conjugate())
        error = away.find_yaw()
        if away.find_tilt() < CALM_TILT and abs(error) < HALF_QUARTER:
            self.yaw += error * min(1.0, seconds / YAW_SETTLING)

    def turn_to(self, hold: str, halfway: Quaternion) -> list[Rotation]:
        """
        Pass to another hold.

        Args:
            hold: The new one.
            halfway: Where the cube was between the last two samples.

        Returns:
            The quarter turns leading to it: the fewest, going by the holds
            the cube went through.

        """
        dates = dict(reversed(self.trail))
        arrival = self.trail[-1][1]
        moves, passed = min(
            find_ways(self.hold, hold),
            key=lambda way: sum(
                0.0 if step in dates else halfway.angle_to(HOLDS[step])
                for step in way[1][:-1]
            ),
        )
        self.hold = hold
        self.trail.clear()

        usual = HOLDS[self.orientation]
        return [
            Rotation(
                name_quarter(
                    usual.conjugate().multiply(QUARTERS[move]).multiply(usual),
                ),
                min(dates.get(step, arrival), arrival),
            )
            for move, step in zip(moves, passed, strict=True)
        ]


def find_crossing(
        before: Quaternion, after: Quaternion,
        origin: Quaternion, target: Quaternion,
) -> float:
    """
    Tell when a cube got nearer to a hold than to another.

    Args:
        before: A sample.
        after: The next one.
        origin: The hold it left.
        target: The one it went to.

    Returns:
        The share of the time between the samples, from 0 to 1.

    """
    left = before.angle_to(target) - before.angle_to(origin)
    gained = after.angle_to(origin) - after.angle_to(target)
    if left <= 0 or left + gained <= 0:
        return 0.0

    return min(1.0, left / (left + gained))


# Every pair of holds is kept, a session goes through few of them
@lru_cache(maxsize=24 * 24)
def find_ways(
        origin: str, target: str,
) -> list[tuple[tuple[str, ...], tuple[str, ...]]]:
    """
    Find the shortest ways from a hold to another one.

    Args:
        origin: The first hold.
        target: Another one.

    Returns:
        The quarter turns of each way, and the holds they lead to.

    """
    # Three quarter turns lead anywhere
    for count in range(1, 4):
        ways = []
        for moves in itertools.product(QUARTERS, repeat=count):
            pose, passed = HOLDS[origin], []
            for move in moves:
                pose = QUARTERS[move].multiply(pose)
                passed.append(pose.find_hold())
            if passed[-1] == target:
                ways.append((moves, tuple(passed)))
        if ways:
            return ways

    return []


def name_quarter(rotation: Quaternion) -> str:
    """
    Name a quarter turn.

    Args:
        rotation: The rotation, a whole quarter turn.

    Returns:
        The move.

    """
    return min(
        QUARTERS, key=lambda move: rotation.angle_to(QUARTERS[move]),
    )
