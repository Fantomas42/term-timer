"""
What the daemon computes for whoever asks, outside any session.

A question is read and checked by the daemon, then computed in a process
of its own (``daemon/calculator.py``). The answers are data: durations
in nanoseconds, dates in epoch seconds, names. Never a color, a table
nor a formatted time.
"""
import logging
import re
from collections import Counter
from collections.abc import Callable
from collections.abc import Iterable
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Final

from cubing_algs.constants import DEFAULT_CUBE_SIZE
from cubing_algs.constants import ORIENTATION_FACE_MOVES

from term_timer.aggregator import SolvesDoctorAggregator
from term_timer.aggregator import SolvesMethodAggregator
from term_timer.analysis import spell_analysis
from term_timer.annotations import ListingFilters
from term_timer.annotations import SessionReport
from term_timer.config import parse_series
from term_timer.daemon.cases import open_pool
from term_timer.daemon.conversion import CONVERSIONS
from term_timer.daemon.conversion import read_conversion
from term_timer.daemon.options import CUBE_SIZES
from term_timer.daemon.options import TrainingOptions
from term_timer.daemon.options import read_reference
from term_timer.daemon.options import read_training_options
from term_timer.daemon.options import session_name
from term_timer.daemon.storage import SolveStore
from term_timer.daemon.storage import StorageError
from term_timer.daemon.storage import TrainingStore
from term_timer.daemon.storage import kind_directory
from term_timer.engine.race import elect_ghost
from term_timer.in_out import load_all_daily_solves
from term_timer.in_out import load_all_solves
from term_timer.in_out import scramble_to_key
from term_timer.methods import METHOD_ANALYSERS
from term_timer.protocol.frames import MATCH_KIND
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import Kind
from term_timer.protocol.frames import ProtocolError
from term_timer.solve import Solve
from term_timer.stats import DailySummary
from term_timer.stats import SolveStatistics
from term_timer.stats import StatisticsTools

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation
    from fsrs import Card

    from term_timer.daemon.settings import Settings

# Solves of one answer, with their moves
MAX_PAGE: Final = 1000

logger = logging.getLogger(__name__)

# Solves diagnosed when nobody says how many
DOCTOR_WINDOW: Final = 50

# Characters naming the scramble of a race, at least, and on a screen
KEY_MINIMUM: Final = 4
KEY_SHORT: Final = 8

# Kinds whose attempts are solves
SOLVED_KINDS: Final = frozenset({
    Kind.SOLVE, Kind.DAILY, Kind.GHOST, MATCH_KIND,
})

DOCTOR_QUERY: Final = 'doctor.get'

# A command of the doctor, as ``term-timer train -s pll -c "Ua"``
TRAIN_COMMAND: Final = re.compile(
    r'term-timer train -s (?P<step>\w+)(?: -c "(?P<case>[^"]+)")?',
)
TRAININGS_QUERY: Final = 'trainings.list'

SORTS: Final = frozenset({'date', 'time'})

AUTO: Final = 'auto'


@dataclass(frozen=True)
class Query:
    """
    A question, read and checked.

    Attributes:
        command: Its name.
        args: Its arguments, completed.
        constants: Settings the answer is computed with, by the name
            of their constant in the configuration. The ones left out
            are the ones of the daemon.

    """

    command: str
    args: dict[str, Any]
    constants: dict[str, Any] = field(default_factory=dict)


# Reading a question, in the daemon


def read_choice(args: Fields, name: str, default: str,
                choices: Callable[[str], bool]) -> str:
    """
    Read a text that only takes some values.

    Args:
        args: What the client says.
        name: Name of the argument.
        default: Value when missing.
        choices: Whether a value is one of them.

    Returns:
        The text.

    Raises:
        BadRequestError: It is another one.

    """
    # Nothing said, or a setting left empty
    value = args.text(name, '') or default
    if not choices(value):
        msg = f'{ name } cannot be { value[:20]!r }'
        raise BadRequestError(msg)

    return value


def read_kind(args: Fields) -> str:
    """
    Read where the solves of a question were made.

    Args:
        args: What the client says.

    Returns:
        The kind, ``solve`` when missing.

    """
    return read_choice(
        args, 'kind', Kind.SOLVE, SOLVED_KINDS.__contains__,
    )


def read_selection(args: Fields) -> dict[str, Any]:
    """
    Read which solves a question is about.

    Args:
        args: What the client says.

    Returns:
        The arguments of ``select``.

    """
    return {
        'cube_size': args.integer(
            'cube_size', DEFAULT_CUBE_SIZE, *CUBE_SIZES,
        ),
        'sessions': [session_name(name) for name in args.texts('sessions')],
        'excluded': args.texts('excluded'),
        'devices': args.texts('devices'),
    }


def read_analysis(args: Fields, settings: 'Settings') -> dict[str, Any]:
    """
    Read how the solves are analysed.

    Args:
        args: What the client says.
        settings: The configuration of the daemon.

    Returns:
        The method and the orientation.

    """
    return {
        'method': read_choice(
            args, 'method', settings.method, METHOD_ANALYSERS.__contains__,
        ),
        'orientation': read_choice(
            args, 'orientation', settings.orientation,
            lambda faces: faces == AUTO or faces in ORIENTATION_FACE_MOVES,
        ),
    }


def read_statistics(
        args: Fields, series: str = '', kinds: tuple[str, ...] = (),
) -> dict[str, Any]:
    """
    Read how the statistics are computed.

    Args:
        args: What the client says.
        series: Constant holding the averages, none when they are not
            to be chosen.
        kinds: Averages this question takes.

    Returns:
        The constants to compute with, the ones said by the client.

    Raises:
        BadRequestError: One of them means nothing.

    """
    constants: dict[str, Any] = {}

    trim = args.text('trim', '')
    if trim:
        if StatisticsTools.normalize_trim(trim) != trim:
            msg = f'trim cannot be { trim[:20]!r }'
            raise BadRequestError(msg)
        constants['STATS_TRIM'] = trim

    if series and 'series' in args.data:
        names = args.texts('series')
        constants[series] = parse_series(names, kinds)
        if len(constants[series]) != len(names):
            msg = 'series is a list of averages, each once'
            raise BadRequestError(msg)

    return constants


def read_filters(args: Fields) -> ListingFilters:
    """
    Read which solves are looked for.

    Args:
        args: What the client says.

    Returns:
        The filters.

    """
    said = Fields(args.data.get('filters'), 'filters')

    def bound(name: str) -> int | None:
        if said.data.get(name) is None:
            return None
        return said.integer(name)

    return ListingFilters(
        with_comments=said.flag('with_comments'),
        without_comments=said.flag('without_comments'),
        connected=said.flag('connected'),
        unconnected=said.flag('unconnected'),
        dnf=said.flag('dnf'),
        plus_two=said.flag('plus_two'),
        no_penalty=said.flag('no_penalty'),
        search_comment=said.text('search_comment', '') or None,
        search_scramble=said.text('search_scramble', '') or None,
        min_time=bound('min_time'),
        max_time=bound('max_time'),
    )


def read_query(  # ruff: ignore[complex-structure, too-many-return-statements, too-many-branches]
        command: str, args: Fields, settings: 'Settings',
) -> Query:
    """
    Read a question, whose errors are told before anything is computed.

    Args:
        command: Its name, one of ``QUERIES``.
        args: What the client says.
        settings: The configuration of the daemon.

    Returns:
        The question.

    """
    if command == 'solves.list':
        return Query(command, {
            'cube_size': args.integer(
                'cube_size', DEFAULT_CUBE_SIZE, *CUBE_SIZES,
            ),
            'kind': read_kind(args),
            'session': session_name(args.text('session', '')),
            'offset': args.integer('offset', 0, 0),
            'limit': args.integer('limit', MAX_PAGE, 1, MAX_PAGE),
        })

    if command == 'sessions.list':
        return Query(command, {
            'cube_sizes': (
                [args.integer('cube_size', None, *CUBE_SIZES)]
                if 'cube_size' in args.data
                else list(range(CUBE_SIZES[0], CUBE_SIZES[1] + 1))
            ),
        })

    if command == 'dailies.list':
        return Query(command, {
            'cube_size': args.integer(
                'cube_size', DEFAULT_CUBE_SIZE, *CUBE_SIZES,
            ),
        })

    if command == TRAININGS_QUERY:
        return Query(command, {'training': read_training_options(args)})

    if command in CONVERSIONS:
        return Query(command, read_conversion(command, args))

    selection = read_selection(args)

    if command == 'ghosts.list':
        return Query(command, {'selection': selection})

    if command == 'ghosts.get':
        return Query(command, {
            'selection': selection, 'reference': read_reference(args),
        })

    if command == 'solves.find':
        return Query(command, {
            'selection': selection,
            'filters': read_filters(args),
            'sort': read_choice(args, 'sort', 'date', SORTS.__contains__),
            'limit': args.integer('limit', 0),
        })

    if command == 'solves.get':
        return Query(command, {
            'selection': {**selection, 'kind': read_kind(args)},
            'number': args.integer('id'),
            'disable_rotations': args.flag('disable_rotations'),
            **read_analysis(args, settings),
        })

    if command == 'stats.get':
        constants = read_statistics(
            args, 'STATS_SESSION_SERIES', ('mo', 'ao'),
        )
        if 'distribution' in args.data:
            constants['STATS_DISTRIBUTION'] = args.number('distribution', 0)
        return Query(command, {'selection': selection}, constants)

    if command == 'graph.get':
        return Query(
            command, {'selection': selection},
            read_statistics(
                args, 'STATS_GRAPH_SERIES', ('mo', 'ao', 'mb', 'mw'),
            ),
        )

    if command == 'cfop.get':
        return Query(
            command,
            {
                'selection': selection,
                'orientation': read_analysis(args, settings)['orientation'],
            },
            read_statistics(args),
        )

    return Query(command, {
        'selection': {**selection, 'kind': read_kind(args)},
        'window': args.integer('window', DOCTOR_WINDOW),
        'trend': args.flag('trend'),
        **read_analysis(args, settings),
    })


def ghost_query(cube_size: int, target: dict[str, Any]) -> Query:
    """
    Ask for the scramble of a race about to open.

    Args:
        cube_size: Size of the cube.
        target: What names the race, already read.

    Returns:
        The question.

    """
    return Query('ghosts.get', {
        'selection': {
            'cube_size': cube_size,
            **{
                name: target.get(name, [])
                for name in ('sessions', 'excluded', 'devices')
            },
        },
        'reference': target['reference'],
    })


# Answering it, in a process of its own


def select(directory: Path, selection: dict[str, Any]) -> list[Solve]:
    """
    Read the solves a question is about.

    Args:
        directory: Where the session files are.
        selection: The cube, the sessions kept or left out, the devices,
            and the kind of solves, ``solve`` when missing.

    Returns:
        The solves of all these sessions together, oldest first.

    Raises:
        StorageError: A file cannot be read.

    """
    kind = selection.get('kind', Kind.SOLVE)
    directory = kind_directory(directory, kind)
    # Made by the first solve of its kind
    if kind != Kind.SOLVE and not directory.exists():
        return []

    try:
        return load_all_solves(
            selection['cube_size'],
            selection['sessions'],
            selection['excluded'],
            selection['devices'],
            directory=directory,
        )
    except (OSError, ValueError, TypeError, AttributeError) as error:
        names = ', '.join(getattr(error, '__notes__', []))
        msg = f'{ names or "The solves" } cannot be read: { error }'
        raise StorageError(msg) from error


def orient(
        solves: list[Solve], orientation: 'CubeOrientation',
) -> list[Solve]:
    """
    Say how the cube was held.

    Args:
        solves: The solves.
        orientation: The faces, or ``auto``.

    Returns:
        The same solves.

    """
    for solve in solves:
        solve.orientation = orientation

    return solves


def list_solves(directory: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Read a page of the solves of a session, oldest first.

    Returns:
        The solves as they are stored, and how many there are.

    """
    store = SolveStore(
        args['cube_size'], args['session'],
        directory=kind_directory(directory, args['kind']),
    )
    store.load()

    offset = args['offset']

    return {
        'total': len(store.known),
        'solves': store.known[offset:offset + args['limit']],
    }


def list_sessions(directory: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Tell what each session holds.

    Returns:
        The sessions, by cube then by name.

    """
    reports: list[SessionReport] = []

    for cube_size in args['cube_sizes']:
        sessions: dict[str, list[Solve]] = {}
        for solve in select(directory, {
                'cube_size': cube_size,
                'sessions': [], 'excluded': [], 'devices': [],
        }):
            sessions.setdefault(solve.session, []).append(solve)

        reports.extend(
            {
                'cube_size': cube_size,
                'name': name,
                'total': len(solves),
                'advanced': sum(1 for solve in solves if solve.advanced),
                'last': solves[-1].date,
                'best': SolveStatistics(cube_size, solves).best,
            }
            for name, solves in sorted(sessions.items())
        )

    return {'sessions': reports}


def list_dailies(directory: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Tell what was done of each daily.

    Returns:
        The times of each day, the oldest one first.

    Raises:
        StorageError: A file cannot be read.

    """
    try:
        solves = load_all_daily_solves(
            args['cube_size'], kind_directory(directory, Kind.DAILY),
        )
    except (OSError, ValueError, TypeError) as error:
        names = ', '.join(getattr(error, '__notes__', []))
        msg = f'{ names or "The dailies" } cannot be read: { error }'
        raise StorageError(msg) from error

    return {
        'total': len(solves),
        'days': [
            {'date': day.isoformat(), 'times': times}
            for day, times in DailySummary(
                args['cube_size'], solves,
            ).sessions.items()
        ],
    }


def ghost_store(
        directory: Path, cube_size: int, key: str,
) -> SolveStore:
    """
    Read the attempts stored for a scramble.

    Args:
        directory: Where the session files are.
        cube_size: Size of the cube.
        key: Key of the scramble.

    Returns:
        The attempts, none when it was never raced.

    """
    store = SolveStore(
        cube_size, key, directory=kind_directory(directory, Kind.GHOST),
    )
    store.load()

    return store


def ghost_keys(directory: Path, cube_size: int) -> list[str]:
    """
    List the scrambles raced so far.

    Args:
        directory: Where the session files are.
        cube_size: Size of the cube.

    Returns:
        Their keys, in alphabetical order.

    """
    prefix = f'{ cube_size }x{ cube_size }x{ cube_size }-'

    return sorted(
        path.stem.removeprefix(prefix)
        for path in kind_directory(directory, Kind.GHOST).glob(
            f'{ prefix }*.json',
        )
        if path.is_file()
    )


def resolve_key(directory: Path, cube_size: int, prefix: str) -> str:
    """
    Find the scramble whose key begins as told.

    A key is the permanent address of a raced scramble: unlike the rank
    of its reference, it survives a deletion, an import or another
    selection.

    Args:
        directory: Where the session files are.
        cube_size: Size of the cube.
        prefix: The first characters of the key.

    Returns:
        The whole key.

    Raises:
        ProtocolError: It is too short, unknown or ambiguous.

    """
    matches = [
        key for key in ghost_keys(directory, cube_size)
        if key.startswith(prefix)
    ]

    msg = ''
    if len(prefix) < KEY_MINIMUM:
        msg = f'A scramble key needs at least { KEY_MINIMUM } characters'
    elif not matches:
        msg = f'Invalid scramble key { prefix }'
    elif len(matches) > 1:
        msg = f'Ambiguous scramble key { prefix }: { ", ".join(matches) }'
    if msg:
        raise ProtocolError(ErrorCode.NOT_FOUND, msg)

    return matches[0]


def get_ghost(directory: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Find a scramble to race, by a solve made on it or by its key.

    The file of a race begins with its reference, so that a scramble is
    still raced once that solve is gone from its own session. The copy of
    that session wins while it is there: it may have been corrected.

    Returns:
        The reference, the key and the name of the scramble, and the
        attempts stored for it.

    Raises:
        ProtocolError: Nothing goes by that name.

    """
    selection, reference = args['selection'], args['reference']
    cube_size = selection['cube_size']
    pool = select(directory, selection)

    if isinstance(reference, int):
        if not 1 <= reference <= len(pool):
            msg = f'Invalid solve #{ reference }'
            raise ProtocolError(ErrorCode.NOT_FOUND, msg)
        rank, solve = reference, pool[reference - 1]
        key = scramble_to_key(str(solve.scramble), cube_size)
        store = ghost_store(directory, cube_size, key)
    else:
        key = resolve_key(directory, cube_size, reference)
        store = ghost_store(directory, cube_size, key)
        if not store.known:
            msg = f'Empty scramble key { reference }'
            raise ProtocolError(ErrorCode.NOT_FOUND, msg)
        solve = store.solves()[0]
        rank = reference_ranks(pool).get(solve.date, 0)
        if rank:
            solve = pool[rank - 1]

    return {
        'key': key,
        'label': f'#{ rank }' if rank else key[:KEY_SHORT],
        'solve': solve.as_save,
        'analysable': solve.analysable,
        'solves': store.known,
    }


def reference_ranks(pool: list[Solve]) -> dict[int, int]:
    """
    Index solves by date, to name a race after the one it started from.

    Args:
        pool: The solves.

    Returns:
        The rank of each date, from 1.

    """
    return {solve.date: rank for rank, solve in enumerate(pool, 1)}


def list_ghosts(directory: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Go through every scramble raced.

    Returns:
        The scrambles, the fastest first and the ones without a time
        last, ``best`` being the time their race has to beat.

    """
    cube_size = args['selection']['cube_size']
    ranks = reference_ranks(select(directory, args['selection']))
    ghosts = []

    for key in ghost_keys(directory, cube_size):
        attempts = ghost_store(directory, cube_size, key).solves()
        if not attempts:
            continue

        first, ghost = attempts[0], elect_ghost(attempts)
        ghosts.append({
            'key': key,
            'id': ranks.get(first.date),
            'date': first.date,
            'scramble': str(first.scramble),
            'attempts': len(attempts),
            'best': ghost.final_time if ghost else 0,
        })

    ghosts.sort(key=lambda ghost: (
        ghost['best'] == 0, ghost['best'], ghost['date'],
    ))

    return {'ghosts': ghosts}


def find_solves(directory: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Look for solves in several sessions at once.

    Returns:
        The solves found, without their moves.

    """
    return dict(statistics(directory, args).listing_report(
        args['limit'], args['sort'], args['filters'],
    ))


def get_solve(directory: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Analyse a solve.

    Returns:
        The solve as it is stored, where it is stored, and its analysis;
        no solve when none has that number.

    """
    solves = select(directory, args['selection'])
    try:
        solve = solves[args['number'] - 1]
    except IndexError:
        return {'total': len(solves), 'solve': None}

    orient([solve], args['orientation'])
    solve.method_name = args['method']
    solve.disable_rotations = args['disable_rotations']

    return {
        'total': len(solves),
        'cube_size': solve.cube_size,
        'session': solve.session,
        'id': solve.solve_id,
        'solve': solve.as_save,
        'analysis': spell_analysis(solve),
    }


def statistics(directory: Path, args: dict[str, Any]) -> SolveStatistics:
    """
    Make statistics of the solves a question is about.

    Returns:
        The statistics, nothing being computed yet.

    """
    selection = args['selection']

    return SolveStatistics(
        selection['cube_size'], select(directory, selection),
    )


def get_stats(directory: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Sum solves up.

    Returns:
        Their figures.

    """
    return dict(statistics(directory, args).summary_report())


def get_graph(directory: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Follow the times of solves, and their averages.

    Returns:
        The points of each line.

    """
    return dict(statistics(directory, args).graph_report())


def get_cfop(directory: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Gather the last layer cases of solves.

    Returns:
        The statistics of each case met.

    """
    solves = orient(
        select(directory, args['selection']), args['orientation'],
    )

    return {
        'total': len(solves),
        **SolvesMethodAggregator('cfop', solves, full=False).report(),
    }


def count_sessions(solves: list[Solve]) -> dict[str, int]:
    """
    Count the solves each session gave.

    Returns:
        The counts by name of session, the largest first.

    """
    return dict(Counter(solve.session for solve in solves).most_common())


def read_cards(
        commands: Iterable[str], directory: Path | None,
) -> dict[str, dict[str, Any]]:
    """
    Tell what the trainer says of the cases the doctor sends to it.

    A training file missing or broken only leaves its step out: it is no
    reason to refuse a diagnosis, and a training tells it.

    Args:
        commands: The commands of the findings.
        directory: Where the training files are, None to read none.

    Returns:
        By command, the step, the case, empty for the whole step, the date
        its card is due, None without one, and how many cards of the step
        are due.

    """
    if directory is None:
        return {}

    now = datetime.now(UTC)
    steps: dict[str, dict[str, Card]] = {}
    told: dict[str, dict[str, Any]] = {}

    for command in commands:
        found = TRAIN_COMMAND.fullmatch(command)
        if not found:
            continue
        step, case = found['step'].upper(), found['case'] or ''
        if step not in steps:
            store = TrainingStore(step, directory=directory)
            try:
                store.load()
            except StorageError as error:
                logger.warning('No card for the doctor: %s', error)
            steps[step] = {
                code: training.fsrs_card
                for code, training in store.known.cases.items()
                if training.fsrs_card is not None
            }
        cards = steps[step]
        if cards:
            card = cards.get(case)
            told[command] = {
                'step': step,
                'case': case,
                'due': card.due.timestamp() if card else None,
                'overdue': sum(card.due <= now for card in cards.values()),
            }

    return told


def get_doctor(directory: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Look for what comes back in the last solves.

    Returns:
        The findings, and the ones of the window before when there is
        one and the trend is asked for, with the solves each session gave
        to both, and the cards of the cases to train.

    """
    solves = orient(
        [
            solve for solve in select(directory, args['selection'])
            if solve.analysable
        ],
        args['orientation'],
    )
    method, count = args['method'], args['window']

    window = solves[-count:]
    former = solves[-2 * count:-count] if args['trend'] else []

    report = (
        SolvesDoctorAggregator(method, window).results if solves else None
    )

    return {
        'analysable': len(solves),
        'report': report,
        'trainings': read_cards(
            [finding['command'] for finding in report['findings']]
            if report else [],
            args.get('directory'),
        ),
        'sessions': count_sessions(window),
        'previous': (
            SolvesDoctorAggregator(method, former).results
            if former else None
        ),
        'previous_sessions': count_sessions(former),
    }


def list_trainings(_solves: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Read what was trained of a step, in the cases a session would take.

    Returns:
        The codes of the cases, in their order, with how many match and
        how many there are, and the ones trained as they are stored.

    """
    training: TrainingOptions = args['training']
    store = TrainingStore(training.step, directory=args['directory'])
    store.load()
    pool = open_pool(training, store.known)
    codes = [chosen.case.code for chosen in pool.cases]
    trained = store.known.cases

    return {
        **pool.as_info,
        'cases': codes,
        'trainings': {
            code: trained[code].as_save for code in codes if code in trained
        },
    }


QUERIES: Final[dict[
    str, Callable[[Path, dict[str, Any]], dict[str, Any]],
]] = {
    'sessions.list': list_sessions,
    'solves.list': list_solves,
    'solves.find': find_solves,
    'solves.get': get_solve,
    'stats.get': get_stats,
    'graph.get': get_graph,
    'cfop.get': get_cfop,
    DOCTOR_QUERY: get_doctor,
    'dailies.list': list_dailies,
    'ghosts.list': list_ghosts,
    'ghosts.get': get_ghost,
    TRAININGS_QUERY: list_trainings,
    **CONVERSIONS,
}
