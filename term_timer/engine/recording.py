"""What a solve went through, its moves and its rotations in their order."""
from typing import Final

from cubing_algs.constants import OPPOSITE_FACES

from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.constants import RESLICE_THRESHOLD_GYROSCOPE
from term_timer.engine.checks import MatchMove
from term_timer.engine.events import RecordedMove

# Nanoseconds between the two faces of a slice, at most
SLICE_SPAN: Final = RESLICE_THRESHOLD_GYROSCOPE * MS_TO_NS_FACTOR


def is_rotation(move: str) -> bool:
    """
    Tell a rotation of the whole cube from the move of a face.

    Args:
        move: The move.

    Returns:
        True for a rotation.

    """
    return move[0] in 'xyz'


def is_slice(
        first: RecordedMove | MatchMove, second: RecordedMove | MatchMove,
) -> bool:
    """
    Tell whether two moves are the ones a cube reports of a slice.

    Args:
        first: A move.
        second: The next one.

    Returns:
        True when two opposite faces turned together, the same way.

    """
    one, other = first.move, second.move
    if OPPOSITE_FACES.get(one[0]) != other[0]:
        return False
    if abs(second.clock - first.clock) > SLICE_SPAN:
        return False
    if '2' in one or '2' in other:
        return '2' in one and '2' in other

    return one.endswith("'") != other.endswith("'")


def place[Recorded: (RecordedMove, MatchMove)](
        entries: list[Recorded], entry: Recorded,
) -> None:
    """
    Write a move or a rotation down, where it happened.

    A rotation is noticed after the fact, once the cube is far enough from
    its former hold: the moves done meanwhile are already there. The moves
    themselves never change places, only the rotations do. The one of a
    slice stays behind its two moves, which is how a slice is read.

    Args:
        entries: What is written already.
        entry: What is to be.

    """
    if is_rotation(entry.move):
        place_rotation(entries, entry)
    else:
        place_move(entries, entry)


def place_rotation[Recorded: (RecordedMove, MatchMove)](
        entries: list[Recorded], entry: Recorded,
) -> None:
    """
    Write a rotation down, among the moves already there.

    Args:
        entries: What is written already.
        entry: The rotation.

    """
    index = len(entries)
    while (
            index
            and not is_rotation(entries[index - 1].move)
            and entries[index - 1].clock > entry.clock
    ):
        index -= 1
    if 0 < index < len(entries) and is_slice(
            entries[index - 1], entries[index],
    ):
        index += 1

    clock = entry.clock
    if index:
        clock = max(clock, entries[index - 1].clock)
    if index < len(entries):
        clock = min(clock, entries[index].clock)
    entries.insert(index, entry._replace(clock=clock))


def place_move[Recorded: (RecordedMove, MatchMove)](
        entries: list[Recorded], entry: Recorded,
) -> None:
    """
    Write a move down, ahead of the rotations that followed it.

    Args:
        entries: What is written already.
        entry: The move.

    """
    first = len(entries)
    while first and is_rotation(entries[first - 1].move):
        first -= 1

    if first and is_slice(entries[first - 1], entry):
        entries[first:] = [
            turn._replace(clock=max(turn.clock, entry.clock))
            for turn in entries[first:]
        ]
        entries.insert(first, entry)
        return

    index = first
    while index < len(entries) and entries[index].clock <= entry.clock:
        index += 1
    entries.insert(index, entry)
