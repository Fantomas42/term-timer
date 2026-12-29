"""
How a cube is held, by plain geometry, for the benches of the gyroscope.

Nothing here comes from the detector being judged. Two frames are used, the
one of the cube, and the one of whoever holds it, both with +X on the right,
+Y above and +Z in front. A hold is told by the faces above and in front.

Only the horizontal of the sensor is unknown: its vertical is the gravity.
"""
import math
from collections.abc import Iterator
from typing import Final

from cubing_algs.parsing import parse_moves
from cubing_algs.transform.slice import unslice_rotation_3x3x3_moves
from cubing_algs.transform.wide import unwide_rotation_3x3x3_moves

from term_timer.bluetooth.gyroscope import Quaternion

Vector = tuple[float, float, float]

IDENTITY: Final = Quaternion(1.0, 0.0, 0.0, 0.0)

FACE_VECTORS: Final[dict[str, Vector]] = {
    'U': (0, 1, 0), 'D': (0, -1, 0),
    'R': (1, 0, 0), 'L': (-1, 0, 0),
    'F': (0, 0, 1), 'B': (0, 0, -1),
}

AXES: Final[dict[str, Vector]] = {
    'x': (1, 0, 0), 'y': (0, 1, 0), 'z': (0, 0, 1),
}

# Quarter turns of the whole cube, as whoever holds it sees them
QUARTERS: Final[dict[str, Quaternion]] = {
    f'{ axis }{ suffix }': Quaternion.from_axis_angle(vector, angle)
    for axis, vector in AXES.items()
    for suffix, angle in (('', -math.pi / 2), ("'", math.pi / 2))
}


def turn_vector(quaternion: Quaternion, vector: Vector) -> Vector:
    """
    Turn a vector.

    Args:
        quaternion: The rotation.
        vector: What it turns.

    Returns:
        The vector, turned.

    """
    turned = quaternion.multiply(
        Quaternion(0.0, *vector),
    ).multiply(quaternion.conjugate())

    return turned.x, turned.y, turned.z


def measure_angle(first: Quaternion, second: Quaternion) -> float:
    """
    Measure how far two orientations are.

    Args:
        first: An orientation.
        second: Another one.

    Returns:
        The angle between them, in degrees, from 0 to 180.

    """
    shared = abs(
        first.w * second.w + first.x * second.x
        + first.y * second.y + first.z * second.z,
    )

    return 2 * math.degrees(math.acos(min(1.0, shared)))


def find_face(quaternion: Quaternion, direction: Vector) -> str:
    """
    Find the face of the cube looking the most in a direction.

    Args:
        quaternion: The orientation of the cube.
        direction: The direction, a unit vector.

    Returns:
        The name of the face.

    """
    return max(FACE_VECTORS, key=lambda face: sum(
        one * other for one, other in zip(
            turn_vector(quaternion, FACE_VECTORS[face]), direction,
            strict=True,
        )
    ))


def find_up(quaternion: Quaternion) -> str:
    """
    Find the face above, the gravity telling it.

    Args:
        quaternion: The orientation of the cube.

    Returns:
        The name of the face.

    """
    return find_face(quaternion, AXES['y'])


def name_hold(quaternion: Quaternion) -> str:
    """
    Name the hold of a cube seen by whoever holds it.

    Args:
        quaternion: The orientation of the cube, for them.

    Returns:
        The faces above and in front.

    """
    return find_up(quaternion) + find_face(quaternion, AXES['z'])


def build_holds() -> dict[str, Quaternion]:
    """
    Build the 24 ways to hold a cube.

    Returns:
        The orientation of each of them, by its name.

    """
    holds = {'UF': IDENTITY}
    pending = [IDENTITY]
    while pending:
        known = pending.pop()
        for quarter in QUARTERS.values():
            turned = quarter.multiply(known).normalize()
            name = name_hold(turned)
            if name not in holds:
                holds[name] = turned
                pending.append(turned)

    return holds


HOLDS: Final = build_holds()


def turn_hold(hold: str, rotation: str) -> str:
    """
    Turn the whole cube.

    Args:
        hold: How it is held.
        rotation: A quarter turn, for whoever holds it.

    Returns:
        How it is held then.

    """
    return name_hold(QUARTERS[rotation].multiply(HOLDS[hold]))


def find_yaw(quaternion: Quaternion) -> float:
    """
    Find how far a rotation turns around the vertical.

    Args:
        quaternion: The rotation.

    Returns:
        The angle, in degrees, from -180 to 180.

    """
    angle = 2 * math.degrees(math.atan2(quaternion.y, quaternion.w))

    return (angle + 180) % 360 - 180


def quarters_of(move: str) -> list[str]:
    """
    Split a move in quarter turns.

    Args:
        move: The move.

    Returns:
        Itself, twice when it is a half turn.

    """
    return [move[:-1]] * 2 if move.endswith('2') else [move]


def split_turns(
        algorithm: str, hold: str,
) -> Iterator[tuple[list[str], list[str]]]:
    """
    Tell what a cube goes through, one move of an algorithm after the other.

    Its centres move with it: a slice is two faces and a rotation.

    Args:
        algorithm: The moves, for whoever holds it.
        hold: How it is held at first.

    Yields:
        The quarter turns of its faces, as it reports them, then the
        rotations of the whole, as they are seen from outside.

    """
    for move in parse_moves(algorithm):
        faces: list[str] = []
        rotations: list[str] = []
        before = hold
        for part in unwide_rotation_3x3x3_moves(
                unslice_rotation_3x3x3_moves(parse_moves(str(move))),
        ):
            for quarter in quarters_of(str(part)):
                if quarter[0] in AXES:
                    rotations.append(quarter)
                    hold = turn_hold(hold, quarter)
                else:
                    faces.append(name_face(before, quarter))
        yield faces, rotations


def name_face(hold: str, move: str) -> str:
    """
    Name a move as the cube does, whatever the way it is held.

    Args:
        hold: How it is held.
        move: The move of a face, for whoever holds it.

    Returns:
        The same one, for the cube.

    """
    return find_face(HOLDS[hold], FACE_VECTORS[move[0]]) + move[1:]


def show_face(hold: str, move: str) -> str:
    """
    Name a move as whoever holds the cube does.

    Args:
        hold: How it is held.
        move: The move of a face, for the cube.

    Returns:
        The same one, for them.

    """
    seen = HOLDS[hold].conjugate()

    return find_face(seen, FACE_VECTORS[move[0]]) + move[1:]


def reported_moves(algorithm: str, hold: str) -> list[str]:
    """
    Tell the moves a cube reports of an algorithm.

    Args:
        algorithm: The moves, for whoever holds it.
        hold: How it is held at first.

    Returns:
        The quarter turns of its faces.

    """
    return [
        face for faces, _ in split_turns(algorithm, hold) for face in faces
    ]


def expected_rotations(algorithm: str, hold: str) -> list[list[str]]:
    """
    Tell the rotations a gyroscope sees in an algorithm.

    Args:
        algorithm: The moves, for whoever holds it.
        hold: How it is held at first.

    Returns:
        The quarter turns of each rotation, those of the slices included.

    """
    return [
        rotations for _, rotations in split_turns(algorithm, hold)
        if rotations
    ]


def held_after(algorithm: str, hold: str) -> str:
    """
    Tell how a cube is held after an algorithm.

    Args:
        algorithm: The moves, for whoever holds it.
        hold: How it is held at first.

    Returns:
        How it is held then.

    """
    for rotations in expected_rotations(algorithm, hold):
        for rotation in rotations:
            hold = turn_hold(hold, rotation)

    return hold


def widest_angle(algorithm: str, hold: str) -> float:
    """
    Tell how far from its start an algorithm takes a cube.

    Args:
        algorithm: The moves, for whoever holds it.
        hold: How it is held at first.

    Returns:
        The widest angle, in degrees.

    """
    start, widest = HOLDS[hold], 0.0
    for rotations in expected_rotations(algorithm, hold):
        for rotation in rotations:
            hold = turn_hold(hold, rotation)
        widest = max(widest, measure_angle(start, HOLDS[hold]))

    return widest
