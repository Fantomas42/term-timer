"""What the daemon computes of a session, spelled for its clients."""
import logging
from typing import TYPE_CHECKING
from typing import Any
from typing import Final

from term_timer import config
from term_timer.engine.events import Event
from term_timer.protocol.frames import RECORD_TOPIC
from term_timer.stats import TARGET_ALWAYS
from term_timer.stats import SolveStatistics
from term_timer.stats import Statistics

if TYPE_CHECKING:
    from term_timer.solve import Solve

logger = logging.getLogger(__name__)

AVERAGES: Final = (5, 12, 100)

ANY_TIME: Final = 'any'


def known(value: int) -> int | None:
    """
    Spell a value version 1 marks as missing with a negative number.

    Args:
        value: The value, 0 for a DNF.

    Returns:
        The value, None when there is not enough solves for it.

    """
    return value if value >= 0 else None


def projection(
        stats: Statistics, size: int,
) -> dict[str, Any] | None:
    """
    Tell what the next solve can do to an average.

    Args:
        stats: Statistics of the session.
        size: Size of the average.

    Returns:
        The reachable range and the time to beat, None when the average
        needs more than one solve to exist.

    """
    best = stats.bpa(size, stats.stack_time)
    worst = stats.wpa(size, stats.stack_time)
    if best == worst == -1:
        return None

    target = stats.target_to_beat_best_ao(size)

    return {
        'size': size,
        'best': known(best),
        'worst': known(worst),
        'target': ANY_TIME if target == TARGET_ALWAYS else known(target),
    }


def stats_report(cube_size: int, solves: list['Solve']) -> dict[str, Any]:
    """
    Compute the averages of a session.

    Args:
        cube_size: Size of the cube.
        solves: The solves, oldest first.

    Returns:
        The payload of ``session.stats``.

    """
    return statistics_report(SolveStatistics(cube_size, solves))


def statistics_report(stats: Statistics) -> dict[str, Any]:
    """
    Spell the averages of a list of times.

    Args:
        stats: Its statistics.

    Returns:
        The payload of ``session.stats``.

    """
    if not stats.total:
        return {
            'count': 0, 'best': None, 'mean': None,
            **{f'ao{ size }': None for size in AVERAGES},
            'delta': None, 'series': [], 'projections': [],
        }

    return {
        'count': stats.total,
        'best': stats.best,
        'mean': stats.mean,
        **{
            f'ao{ size }': known(stats.ao(size, stats.stack_time))
            for size in AVERAGES
        },
        'delta': stats.delta if stats.total > 1 else None,
        'series': [
            {
                'kind': kind,
                'size': size,
                'value': getattr(stats, kind)(size, stats.stack_time),
            }
            for kind, size in config.STATS_LIVE_SERIES
            if stats.total >= size
        ],
        'projections': [
            row for size in config.STATS_AO_PROJECTIONS
            if (row := projection(stats, size)) is not None
        ],
    }


def broken_records(
        cube_size: int,
        before: list['Solve'],
        after: list['Solve'],
) -> list[tuple[str, int, int]]:
    """
    Find the records a solve broke, the ones version 1 celebrates.

    Args:
        cube_size: Size of the cube.
        before: The solves without it.
        after: The solves with it.

    Returns:
        The kind, the value and the former value of each record.

    """
    return find_records(
        SolveStatistics(cube_size, before), SolveStatistics(cube_size, after),
    )


def find_records(
        former: Statistics, latter: Statistics,
) -> list[tuple[str, int, int]]:
    """
    Find the records the last of some times broke.

    Args:
        former: Statistics of the times without it.
        latter: Statistics of the times with it.

    Returns:
        The kind, the value and the former value of each record.

    """
    if not former.total:
        return []

    records = []

    if latter.best < former.best:
        records.append(('single', latter.best, former.best))

    for kind, size in config.STATS_SESSION_SERIES:
        if latter.total < size:
            continue

        value = getattr(latter, kind)(size, latter.stack_time)
        best = getattr(former, f'best_{ kind }')(size)
        if 0 < value < best:
            records.append((f'{ kind }{ size }', value, best))

    return records


def record_event(
        scope: str, record: tuple[str, int, int], counter: int,
        **details: Any,  # ruff: ignore[any-type]
) -> Event:
    """
    Spell a record.

    Args:
        scope: What the value was read against.
        record: The kind, the value and the former value.
        counter: Rank of the attempt in the session.
        details: What else there is to say of it.

    Returns:
        The event announcing it.

    """
    kind, value, previous = record

    return Event(RECORD_TOPIC, {
        'kind': kind,
        'scope': scope,
        'value': value,
        'previous': previous,
        'delta': value - previous,
        'counter': counter,
        **details,
    })


def solve_steps(solve: 'Solve') -> list[dict[str, Any]]:
    """
    Break a solve down into the steps of its method.

    Args:
        solve: The solve, whatever its fate.

    Returns:
        One object per step, none when it cannot be analysed: a time is
        never lost because its analysis failed.

    """
    try:
        if not solve.analysable or solve.method_applied is None:
            return []

        return [
            {
                'name': step['name'],
                'type': step['type'],
                'moves': str(step['moves_prettified']),
                'case': step['case'],
                'qtm': step['qtm'],
                'total': step['total'],
                'recognition': step['recognition'],
                'execution': step['execution'],
            }
            for step in solve.method_applied.summary
        ]
    except Exception:
        logger.exception('The solve of %d cannot be analysed', solve.date)
        return []


def solve_report(
        solve: 'Solve', counter: int, *, free_play: bool,
) -> dict[str, Any]:
    """
    Spell a settled solve, the way version 1 publishes it.

    Args:
        solve: The solve.
        counter: Rank of the attempt in the session.
        free_play: Whether it is not written.

    Returns:
        The payload of ``session.solve``.

    """
    return {
        **solve.as_save,
        'flag': solve.flag,
        'counter': counter,
        'session': solve.session,
        'cube_size': solve.cube_size,
        'free_play': free_play,
        'steps': solve_steps(solve),
    }
