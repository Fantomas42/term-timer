"""Rules of a race, several attempts on one scramble."""
import operator
from collections.abc import Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from term_timer.solve import Solve
    from term_timer.solve import SolveData


def elect_ghost(attempts: Iterable['Solve']) -> 'Solve | None':
    """
    Elect the ghost to beat: the fastest attempt on the scramble.

    Every attempt counts, on a cube or on a keyboard. Times are compared
    with their penalty: a DNF has none, and a +2 races with the two
    seconds it costs. The oldest one wins a tie.

    Args:
        attempts: The attempts, oldest first.

    Returns:
        The ghost, None when nothing was timed yet.

    """
    return min(
        (attempt for attempt in attempts if attempt.final_time),
        key=operator.attrgetter('final_time'),
        default=None,
    )


def join_reference(
        history: list['SolveData'], reference: 'SolveData',
) -> list['SolveData']:
    """
    Make the reference of a race one of its attempts.

    It is an attempt like any other, so the records and the averages have
    something to compare the first race to, and the file of the race
    holds all it needs. The date tells whether the reference is there
    already, and the copy given wins: what was corrected in its own
    session reaches the race.

    Args:
        history: The attempts stored for the scramble.
        reference: The solve whose scramble is raced.

    Returns:
        The attempts, oldest first.

    """
    return sorted(
        [
            *(
                attempt for attempt in history
                if attempt['date'] != reference['date']
            ),
            reference,
        ],
        key=operator.itemgetter('date'),
    )
