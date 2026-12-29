"""Algorithm transformation utilities for humanizing and prettifying moves."""
from collections.abc import Callable
from functools import lru_cache

from cubing_algs.algorithm import Algorithm
from cubing_algs.constants import ORIENTATION_FACE_MOVES
from cubing_algs.move import Move
from cubing_algs.parsing import parse_moves
from cubing_algs.transform.degrip import degrip_full_moves
from cubing_algs.transform.invert import invert_moves
from cubing_algs.transform.optimize import optimize_do_undo_moves
from cubing_algs.transform.optimize import optimize_double_moves
from cubing_algs.transform.optimize import optimize_repeat_three_moves
from cubing_algs.transform.optimize import optimize_triple_moves
from cubing_algs.transform.pause import pause_moves
from cubing_algs.transform.rotation import compress_ending_rotations
from cubing_algs.transform.slice import reslice_timed_3x3x3_moves
from cubing_algs.transform.timing import untime_moves
from cubing_algs.transform.translate import translate_moves
from cubing_algs.transform.translate import translate_pov_moves
from cubing_algs.transform.wide import rewide_3x3x3_moves
from cubing_algs.transform.wide import rewide_timed_3x3x3_moves
from cubing_algs.vcube import VCube

from term_timer.constants import RESLICE_THRESHOLD
from term_timer.constants import RESLICE_THRESHOLD_GYROSCOPE
from term_timer.constants import REWIDE_THRESHOLD_GYROSCOPE


def humanize_moves_without_rotation(
        algorithm: Algorithm,
        *, allow_ending_rotations: bool = True,
) -> Algorithm:
    """
    Transform to human-readable format.

    Returns:
        Humanized algorithm with resliced and rewide moves.

    """
    humanized = algorithm.transform(
        reslice_timed_3x3x3_moves(RESLICE_THRESHOLD, (2,)),
        degrip_full_moves,
        rewide_3x3x3_moves,
        compress_ending_rotations,
        to_fixpoint=True,
    )

    if (
            not allow_ending_rotations
            and humanized
            and humanized[-1].is_rotation_move
    ):
        return algorithm

    return humanized


def humanize_moves_with_rotation(algorithm: Algorithm) -> Algorithm:
    """
    Transform to human-readable format.

    Returns:
        Humanized algorithm with POV translations and gyroscope timing.

    """
    seen = algorithm.transform(translate_pov_moves)
    count = count_opening_rotations(seen)

    return seen[:count] + seen[count:].transform(
        reslice_timed_3x3x3_moves(RESLICE_THRESHOLD_GYROSCOPE, (3,)),
        rewide_timed_3x3x3_moves(REWIDE_THRESHOLD_GYROSCOPE),
    )


def count_opening_rotations(algorithm: Algorithm) -> int:
    """
    Count the rotations a solve opens with.

    They tell how the cube was held, and are dated like the first move:
    read with it, they would make a wide move nobody did.

    Args:
        algorithm: The timed moves.

    Returns:
        The rotations dated from the very start, ahead of a move.

    """
    for count, move in enumerate(algorithm):
        if move.timed != 0:
            return 0
        if not move.is_rotation_move:
            return count

    return 0


def drop_rotations(algorithm: Algorithm) -> Algorithm:
    """
    Keep the moves only, a rotation of the cube being none.

    The time of a rotation is left between the two moves around it.

    Args:
        algorithm: What was done, as the cube reports it.

    Returns:
        The moves, dated as they were.

    """
    return Algorithm(
        move for move in algorithm if not move.is_rotation_move
    )


def follow_moves(
        algorithm: Algorithm, rotations: Algorithm, *, back: bool = False,
) -> Algorithm:
    """
    Name moves as they are seen once the cube is turned.

    Args:
        algorithm: The moves, as they were seen before.
        rotations: What is done of the cube in between.
        back: Whether the moves were seen after it instead, and are to be
            named as they were before.

    Returns:
        The same moves of the same layers, dated as they were.

    """
    if back:
        rotations = rotations.transform(invert_moves)

    return translate_moves(rotations.transform(untime_moves))(algorithm)


@lru_cache(maxsize=6 * 9 * 2)
def follow_face(face: str, rotation: str, *, back: bool = False) -> str:
    """
    Name a face as it is seen once the cube is turned.

    Args:
        face: The face, as it was seen before.
        rotation: The rotation done.
        back: Whether the face was seen after it instead.

    Returns:
        Where the same layer is.

    """
    return follow_moves(
        parse_moves(face), parse_moves(rotation), back=back,
    )[0].base_move


def cancel_moves(algorithm: Algorithm) -> Algorithm:
    """
    Take out the moves undone, or done the long way.

    A layer is followed through the rotations, which change its name for the
    solver and not what was done of it: they all stay in place.

    Args:
        algorithm: The moves, as the solver sees them.

    Returns:
        The moves which were enough.

    """
    def cancel(moves: Algorithm) -> Algorithm:
        return moves.transform(
            optimize_do_undo_moves,
            optimize_repeat_three_moves,
            optimize_triple_moves,
            to_fixpoint=True,
        )

    if not algorithm.has_rotations:
        return cancel(algorithm)

    # Every move named from the first hold, its place being its date
    settled = Algorithm()
    rotations = Algorithm()
    for place, move in enumerate(algorithm):
        if move.is_rotation_move:
            rotations.append(move)
        else:
            settled += follow_moves(
                Algorithm([Move(f'{ move.untimed }@{ place }')]),
                rotations, back=True,
            )
    kept = {move.timed: move.untimed for move in cancel(settled)}

    left = Algorithm()
    rotations = Algorithm()
    for place, move in enumerate(algorithm):
        if move.is_rotation_move:
            rotations.append(move)
            left.append(move)
        elif place in kept:
            left += follow_moves(
                Algorithm([Move(f'{ kept[place] }{ move.time }')]), rotations,
            )

    return left


def pause_turns(
        speed: int, factor: int, *, multiple: bool = False,
) -> Callable[[Algorithm], Algorithm]:
    """
    Mark the pauses between two moves, whatever rotations are between them.

    Args:
        speed: Milliseconds a move takes.
        factor: How many times that speed makes a pause.
        multiple: Whether a long pause is marked several times.

    Returns:
        A function marking the pauses, the rotations staying in place.

    """
    mark = pause_moves(speed, factor, multiple=multiple)

    def insert_pauses(algorithm: Algorithm) -> Algorithm:
        if not algorithm.has_rotations or any(
                not move.is_timed for move in algorithm
        ):
            return mark(algorithm)

        marked = iter(mark(drop_rotations(algorithm)))
        moves: list[Move] = []
        between: list[Move] = []
        for move in algorithm:
            if move.is_rotation_move:
                between.append(move)
                continue
            # The pauses told ahead of the move, then the move itself
            pauses = []
            for told in marked:
                if not told.is_pause:
                    break
                pauses.append(told)
            moves += sorted([*pauses, *between], key=lambda one: one.timed)
            moves.append(move)
            between = []

        return Algorithm([*moves, *between])

    return insert_pauses


def ends_with_rotation(algorithm: Algorithm) -> bool:
    """
    Tell whether the last rotation is a part of the move ahead of it.

    A slice, or a wide move, is told as faces and a rotation.

    Args:
        algorithm: Timed moves, as the solver sees them, the rotation being
            the last one.

    Returns:
        True when they are read as a single move.

    """
    read = humanize_moves_with_rotation(algorithm)

    return bool(read) and not read[-1].is_rotation_move


def humanize_moves(algorithm: Algorithm) -> Algorithm:
    """
    Transform to human-readable format.

    Returns:
        Humanized algorithm using rotation-specific or standard method.

    """
    if algorithm.has_rotations:
        return humanize_moves_with_rotation(algorithm)

    return humanize_moves_without_rotation(
        algorithm,
        allow_ending_rotations=True,
    )


def humanize_moves_unsecured(algorithm: Algorithm) -> Algorithm:
    """
    Transform to human-readable format.

    But does not allow trailing rotations after transformation.
    Should be renammed or removed once things are stabilized.

    Returns:
        Humanized algorithm using rotation-specific or standard method.

    """
    if algorithm.has_rotations:
        return humanize_moves_with_rotation(algorithm)

    return humanize_moves_without_rotation(
        algorithm,
        allow_ending_rotations=False,
    )


def prettify_moves(algorithm: Algorithm) -> Algorithm:
    """
    Optimize algorithm representation.

    Returns:
        Optimized algorithm with timing removed and double moves merged.

    """
    return algorithm.transform(
        untime_moves,
        optimize_double_moves,
    )


# Every hold, turned by every rotation leading to another one
@lru_cache(maxsize=24 * 24)
def turn_hold(hold: str, rotations: str) -> str:
    """
    Turn the whole cube.

    Args:
        hold: How it is held, its faces above and in front.
        rotations: What is done, for whoever holds it.

    Returns:
        How it is held then.

    """
    cube = VCube()
    for moves in (ORIENTATION_FACE_MOVES[hold], rotations):
        if moves:
            cube.rotate(moves)

    # The centers of the faces above and in front
    return cube.state[4] + cube.state[22]


@lru_cache(maxsize=24 * 24)
def find_turn(origin: str, target: str) -> str:
    """
    Find the rotations leading from a hold to another one.

    Args:
        origin: How the cube is held.
        target: How it has to be.

    Returns:
        Two rotations at most, for whoever holds it, a half turn being one.

    """
    return next(
        moves for moves in ORIENTATION_FACE_MOVES.values()
        if turn_hold(origin, moves) == target
    )


def count_lasting_rotations(algorithm: Algorithm) -> int:
    """
    Count the rotations a solver did between two moves, and kept.

    Turning the cube to look at it, then back, is no rotation of the
    solve. What comes before the first move is the inspection going on,
    and what comes after the last one is the cube being put down. The
    rotation of a slice or of a wide move belongs to that move.

    Args:
        algorithm: What was done, as the cube reports it.

    Returns:
        The rotations, a half turn being one.

    """
    if not algorithm.has_rotations:
        return 0

    count = 0
    started = False
    hold = 'UF'
    for move in humanize_moves(algorithm):
        if move.is_rotation_move:
            hold = turn_hold(hold, str(move.untimed))
            continue
        if started:
            count += len(find_turn('UF', hold).split())
        started, hold = True, 'UF'

    return count
