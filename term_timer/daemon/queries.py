"""
What the daemon computes for whoever asks, outside any session.

A question is read and checked by the daemon, then computed in a process
of its own (``daemon/calculator.py``). The answers are data: durations
in nanoseconds, dates in epoch seconds, names. Never a color, a table
nor a formatted time.
"""
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field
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
from term_timer.daemon.options import CUBE_SIZES
from term_timer.daemon.options import session_name
from term_timer.daemon.storage import SolveStore
from term_timer.daemon.storage import StorageError
from term_timer.in_out import load_all_solves
from term_timer.methods import METHOD_ANALYSERS
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import Fields
from term_timer.solve import Solve
from term_timer.stats import SolveStatistics
from term_timer.stats import StatisticsTools

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation

    from term_timer.daemon.settings import Settings

# Solves of one answer, with their moves
MAX_PAGE: Final = 1000

# Solves diagnosed when nobody says how many
DOCTOR_WINDOW: Final = 50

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


def read_query(  # noqa: PLR0911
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

    selection = read_selection(args)

    if command == 'solves.find':
        return Query(command, {
            'selection': selection,
            'filters': read_filters(args),
            'sort': read_choice(args, 'sort', 'date', SORTS.__contains__),
            'limit': args.integer('limit', 0),
        })

    if command == 'solves.get':
        return Query(command, {
            'selection': selection,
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
        'selection': selection,
        'window': args.integer('window', DOCTOR_WINDOW),
        'trend': args.flag('trend'),
        **read_analysis(args, settings),
    })


# Answering it, in a process of its own


def select(directory: Path, selection: dict[str, Any]) -> list[Solve]:
    """
    Read the solves a question is about.

    Args:
        directory: Where the session files are.
        selection: The cube, the sessions kept or left out, the devices.

    Returns:
        The solves of all these sessions together, oldest first.

    Raises:
        StorageError: A file cannot be read.

    """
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
        args['cube_size'], args['session'], directory=directory,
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


def get_doctor(directory: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Look for what comes back in the last solves.

    Returns:
        The findings, and the ones of the window before when there is
        one and the trend is asked for.

    """
    solves = orient(
        [
            solve for solve in select(directory, args['selection'])
            if solve.analysable
        ],
        args['orientation'],
    )
    method, count = args['method'], args['window']

    former = solves[-2 * count:-count] if args['trend'] else []

    return {
        'analysable': len(solves),
        'report': (
            SolvesDoctorAggregator(method, solves[-count:]).results
            if solves else None
        ),
        'previous': (
            SolvesDoctorAggregator(method, former).results
            if former else None
        ),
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
    'doctor.get': get_doctor,
}
