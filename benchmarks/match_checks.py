"""
The checks of the arena, on solves nobody cheated in.

The thresholds of ``term_timer/engine/checks.py`` are set on them: each one
that comes out is told with its reasons, and the figures say how far the
others are from it. Run it again with the solves of someone else, faster
above all.

Five days of August 2026 do come out, a cube having lost some moves: since
then its driver was written again, and nothing else does.

    python -m benchmarks.match_checks
    python -m benchmarks.match_checks LOG… SESSION.json…

A log has the clock of the cube, its counter, and the date each move got to
the program: the lateness is the one of the cube and of its radio, without
a network. A session file only has the moves and their dates.

Of these, one told after the fact is not known: its date going backwards is
left out. A solve of a log is not told from one given up: under 40 moves it
is left out too. It exits with 1 when there was nothing to read.
"""
# ruff: file-ignore[print]
import argparse
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Final
from typing import NamedTuple

from cubing_algs.algorithm import Algorithm
from cubing_algs.move import Move
from cubing_algs.transform.optimize import optimize_double_moves
from cubing_algs.vcube import VCube

from term_timer.bluetooth.replay import parse_timed_moves
from term_timer.constants import DAILY_DIRECTORY
from term_timer.constants import LOGGING_DIRECTORY
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.constants import SECOND
from term_timer.constants import SOLVES_DIRECTORY
from term_timer.engine.checks import CLOCK_TOLERANCE
from term_timer.engine.checks import DRIFT_THRESHOLD
from term_timer.engine.checks import LATE_THRESHOLD
from term_timer.engine.checks import LEAST_VARIATION
from term_timer.engine.checks import MOST_TPS
from term_timer.engine.checks import SOLVER_TURNS
from term_timer.engine.checks import MatchMove
from term_timer.engine.checks import MoveChecks
from term_timer.engine.checks import find_doubts
from term_timer.engine.checks import measure_drift
from term_timer.engine.checks import measure_lead
from term_timer.engine.checks import measure_speed
from term_timer.engine.checks import measure_variation

FEWEST_MOVES: Final = 40

# Commands whose attempts are whole solves
COMMANDS: Final = ('solve', 'daily', 'ghost', 'routine', 'battle')

COMMAND_RE: Final = re.compile(r'started on .* command: \S+ (\w+)')

MOVE_RE: Final = re.compile(
    r'^(\d\d):(\d\d):(\d\d)\.(\d{3}) .*Event (MOVE|MOVE_HISTORY) '
    r'clock=(\d+) serial=(\d+) (?:cube_timestamp=([\d.]+))?.* move=(\S+)',
)

STATE_RE: Final = re.compile(r'Passing to state (\w+)\s*: ?(\d+)')

# How long before the start of a solve its first move may be dated: the
# state was once noted after it
START_MARGIN: Final = 60 * MS_TO_NS_FACTOR


class Solve(NamedTuple):
    """A recorded solve, and where it comes from."""

    source: str
    moves: list[MatchMove]


def read_log(path: Path) -> Iterator[Solve]:
    """
    Read the solves of a log.

    Args:
        path: The log.

    Yields:
        The solves, in their order.

    """
    whole, start = False, 0
    moves: list[MatchMove] = []

    with path.open(encoding='utf-8', errors='replace') as lines:
        for line in lines:
            if found := COMMAND_RE.search(line):
                whole, start, moves = found[1] in COMMANDS, 0, []
            elif found := MOVE_RE.match(line):
                hours, minutes, seconds, milliseconds = map(
                    int, found.groups()[:4],
                )
                wall = (hours * 60 + minutes) * 60 + seconds
                moves.append(MatchMove(
                    found[9], int(found[6]),
                    round(float(found[8])) if found[8] else None,
                    int(found[7]), found[5] == 'MOVE_HISTORY',
                    wall * SECOND + milliseconds * MS_TO_NS_FACTOR,
                ))
            elif found := STATE_RE.search(line):
                state, clock = found[1], int(found[2])
                if state == 'SOLVING':
                    start = clock
                elif state == 'STOP' and start:
                    solve = [
                        move for move in moves
                        if start - START_MARGIN <= move.clock
                        <= clock + MS_TO_NS_FACTOR
                    ]
                    if whole and len(solve) >= FEWEST_MOVES:
                        yield Solve(path.name, solve)
                    start, moves = 0, []


def read_session(path: Path) -> Iterator[Solve]:
    """
    Read the solves of a session file.

    Args:
        path: The file.

    Yields:
        Those that have their moves, and were not given up.

    """
    for number, solve in enumerate(json.loads(path.read_text('utf-8')), 1):
        if '@' in solve.get('moves', '') and solve.get('flag') != 'DNF':
            yield Solve(f'{ path.name } #{ number }', [
                MatchMove(move, milliseconds * MS_TO_NS_FACTOR)
                for move, milliseconds in parse_timed_moves(solve['moves'])
            ])


def check(solve: Solve) -> tuple[list[str], dict[str, float]]:
    """
    Judge a solve as the arena would, its GO being its first move.

    Args:
        solve: The solve.

    Returns:
        What is held against it, and the figures it comes from.

    """
    checks = MoveChecks()
    moves = [
        move for move in solve.moves if not Move(move.move).is_rotation_move
    ]
    for move in moves:
        checks.follow(
            move.clock, move.serial, move.arrival, history=move.history,
        )

    # It ends solved: undone, it says where it started from
    turned = Algorithm([Move(move.move) for move in moves])
    cube = VCube()
    for turn in reversed(turned):
        cube.rotate(turn.inverted)

    at = moves[0].clock
    # The promptest move tells how far the two clocks are
    go_date = at + min((
        move.arrival - move.clock for move in moves
        if move.arrival is not None
    ), default=0)

    figures: dict[str, float] = {
        'most seconds late': (
            max(checks.offsets) - min(checks.offsets)
        ) / SECOND if checks.offsets else 0,
        'most seconds late at the end': (
            measure_lead(moves, at, go_date) / SECOND
        ),
        'most drift of the cube, %': measure_drift(moves) * 100,
        'least variation of the rhythm': measure_variation(moves),
        'most quarter turns a second': measure_speed(turned, moves),
        'fewest turns': len(turned.transform(optimize_double_moves)),
    }

    return [
        *(checks.reasons if checks.offsets else ()),
        *find_doubts(moves, at, go_date, cube.state, by_hand=True),
    ], figures


LIMITS: Final[dict[str, float]] = {
    'most seconds late': LATE_THRESHOLD / SECOND,
    'most seconds late at the end': DRIFT_THRESHOLD / SECOND,
    'most drift of the cube, %': CLOCK_TOLERANCE * 100,
    'least variation of the rhythm': LEAST_VARIATION,
    'most quarter turns a second': MOST_TPS,
    'fewest turns': SOLVER_TURNS,
}


def main(arguments: list[str]) -> int:
    """
    Check every solve, and tell the worst ones.

    Args:
        arguments: What follows the name of the program.

    Returns:
        The exit code.

    """
    parser = argparse.ArgumentParser(prog='python -m benchmarks.match_checks')
    parser.add_argument(
        'paths', nargs='*', type=Path,
        help='logs and session files, those of ~/.term_timer by default',
    )
    paths = parser.parse_args(arguments).paths or [
        *sorted(LOGGING_DIRECTORY.glob('term-timer-*.log')),
        *sorted(SOLVES_DIRECTORY.glob('*.json')),
        *sorted(DAILY_DIRECTORY.glob('*.json')),
    ]

    count = accused = 0
    worst: dict[str, tuple[float, str]] = {}
    for path in paths:
        read = read_session if path.suffix == '.json' else read_log
        for solve in read(path):
            count += 1
            reasons, figures = check(solve)
            if reasons:
                accused += 1
                print(f'{ solve.source }: { ", ".join(reasons) }')
            for name, figure in figures.items():
                former = worst.get(name, (figure, solve.source))
                keep = max if name.startswith('most') else min
                worst[name] = keep(former, (figure, solve.source))

    print(f'\n{ count } solves, { accused } refused or suspect\n')
    for name, (figure, source) in worst.items():
        print(
            f'{ name:31}{ figure:8.2f}   limit { LIMITS[name]:5.2f}   '
            f'{ source }',
        )

    return 0 if count else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
