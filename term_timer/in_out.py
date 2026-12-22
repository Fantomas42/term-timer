"""Load and save solve data to and from JSON files."""
import json
import operator
import os
import re
import tempfile
from hashlib import blake2s
from pathlib import Path

from cubing_algs.algorithm import Algorithm
from cubing_algs.exceptions import InvalidMoveError
from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube
from fsrs import Card
from fsrs import State

from term_timer.constants import DAILY_DIRECTORY
from term_timer.constants import SOLVES_DIRECTORY
from term_timer.constants import TRAININGS_DIRECTORY
from term_timer.fsrs.storage import CaseTraining
from term_timer.fsrs.storage import CaseTrainingData
from term_timer.fsrs.storage import Trainings
from term_timer.solve import Solve
from term_timer.solve import SolveData

SCRAMBLE_LINE = re.compile(r'Scramble #\d+:\s*(.+?)(?:\s*//.*)?$')


def scramble_to_key(scramble: str, cube_size: int = 3) -> str:
    """
    Turn a scramble into a filesystem- and URL-safe session key.

    The key names a cube state, not a spelling: the scramble is applied
    to a solved virtual cube and its facelets are digested. Two ways of
    writing the same scramble — an extra space, a ``R2'`` for a ``R2``,
    a solve imported from csTimer and the same one replayed, or two
    different move sequences reaching the same state — therefore share
    one ghost file, where a digest of the raw text silently forked them.
    Whole-cube rotations are not normalized away: they do change the
    state, but no scramble source emits them.

    Digesting also keeps the key short whatever the cube size: spelling
    the moves out overflows the 255 bytes a filename allows from the
    6x6x6 up.

    Args:
        scramble: The scramble moves, in any equivalent spelling.
        cube_size: Size of the cube the scramble applies to.

    Returns:
        The transformed session key (e.g. ``"c3fd54cd2d5f8b4f"``).

    """
    cube = VCube(size=cube_size)
    cube.rotate(scramble)

    return blake2s(cube.state.encode(), digest_size=8).hexdigest()


def fsrs_card_from_data(raw: 'CaseTrainingData') -> Card | None:
    """
    Deserialize an optional FSRS card from raw training data.

    Returns:
        Card instance if fsrs data is present, None otherwise.

    """
    if 'fsrs' not in raw:
        return None

    card = Card.from_dict(raw['fsrs'])
    if card.state == State.Review:
        # Temporary repair, to remove once existing training files have
        # been re-saved: legacy files serialized step 0 instead of None,
        # violating the py-fsrs invariant for Review cards.
        card.step = None

    return card


def load_solves(
        cube: int,
        session: str,
        directory: Path = SOLVES_DIRECTORY,
) -> list[Solve]:
    """
    Load solves from file for given cube size and session.

    Returns:
        List of Solve objects loaded from the JSON file.

    Raises:
        ValueError: The file is no JSON, its name being in the notes.
        TypeError: The file holds something else than solves, likewise.

    """
    if session == 'default':
        session = ''

    suffix = (session and f'-{ session }') or ''

    source = directory / f'{ cube }x{ cube }x{ cube }{ suffix }.json'

    if source.exists():
        try:
            with source.open('r', encoding='utf-8') as fd:
                datas: list[SolveData] = json.load(fd)

            return [
                Solve(
                    **data,
                    session=session,
                    cube_size=cube,
                    solve_id=i + 1,
                    directory=directory,
                )
                for i, data in enumerate(datas)
            ]
        except (ValueError, TypeError) as error:
            # Several files are read at once: which one is broken
            error.add_note(source.name)
            raise

    return []


def load_all_solves(
        cube: int,
        includes: list[str],
        excludes: list[str],
        devices: list[str],
        directory: Path = SOLVES_DIRECTORY,
) -> list[Solve]:
    """
    Load all solves from multiple sessions with filters.

    Returns:
        Deduplicated and sorted list of Solve objects from all sessions.

    """
    if len(includes) == 1:
        solves = load_solves(cube, includes[0], directory=directory)
    else:
        prefix = f'{ cube }x{ cube }x{ cube }-'

        solves = []
        sessions = ['default'] + [
            f.name.split(prefix, 1)[1].replace('.json', '')
            for f in directory.iterdir()
            if (
                    f.is_file()
                    and f.name.startswith(prefix)
                    and not f.name.endswith('~')
            )
        ]

        if includes:
            for session_name in sessions:
                if session_name in includes:
                    solves.extend(
                        load_solves(cube, session_name, directory=directory),
                    )
        else:
            for session_name in sessions:
                if session_name not in excludes:
                    solves.extend(
                        load_solves(cube, session_name, directory=directory),
                    )

    if devices:
        solves = [solve for solve in solves if solve.device in devices]

    uniques = {}
    for solve in solves:
        uniques[solve.date] = solve

    return sorted(uniques.values(), key=operator.attrgetter('date'))


def load_all_daily_solves(
        cube: int, directory: Path | None = None,
) -> list[Solve]:
    """
    Load all solves from all daily sessions.

    Returns:
        Sorted list of Solve objects from every daily session file.

    """
    prefix = f'{ cube }x{ cube }x{ cube }-'
    directory = directory or DAILY_DIRECTORY

    solves = []
    if directory.exists():
        for f in sorted(directory.iterdir()):
            is_session = (
                f.is_file()
                and f.name.startswith(prefix)
                and not f.name.endswith('~')
            )
            if is_session:
                session = f.name.split(prefix, 1)[1].replace('.json', '')
                solves.extend(
                    load_solves(cube, session, directory=directory),
                )

    return sorted(solves, key=operator.attrgetter('date'))


def save_solves(
        cube: int,
        session: str,
        solves: list[Solve],
        directory: Path = SOLVES_DIRECTORY,
) -> bool:
    """
    Save solves to file for given cube size and session.

    Returns:
        True if save was successful.

    """
    if session == 'default':
        session = ''

    suffix = (session and f'-{ session }') or ''

    source = directory / f'{ cube }x{ cube }x{ cube }{ suffix }.json'

    data = [s.as_save for s in solves]

    dumped = json.dumps(data, indent=1)

    write_atomically(source, dumped)

    return True


def write_atomically(source: Path, content: str) -> None:
    """
    Replace the content of a file whole, or leave it untouched.

    The content is written to a temporary file of the same directory,
    then renamed over the source: a reader never sees a truncated file,
    and a failure or a kill in the middle of the write keeps the
    previous content. The temporary name starts with a dot and does not
    end with ``.json``, so no listing of sessions or steps can pick it.
    """
    descriptor, temporary = tempfile.mkstemp(
        dir=source.parent,
        prefix=f'.{ source.name }.',
        suffix='.tmp',
    )
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as fd:
            fd.write(content)
        Path(temporary).replace(source)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def trainings_from_data(
        method: str,
        step: str,
        raw_data: dict[str, CaseTrainingData],
) -> Trainings:
    """
    Build trainings from the raw content of a training file.

    Returns:
        Trainings object holding one CaseTraining per case of the file.

    """
    cases = {
        case_code: CaseTraining(
            code=case_code,
            last_date=data['last_date'],
            timings=data['timings'],
            fsrs_card=fsrs_card_from_data(data),
            solution=data.get('solution', ''),
        )
        for case_code, data in raw_data.items()
    }

    return Trainings(method=method, step=step, cases=cases)


def trainings_path(method: str, step: str) -> Path:
    """
    Locate the training file of a method step.

    Returns:
        Path of the JSON file, whether it exists or not.

    """
    return TRAININGS_DIRECTORY / method / f'{ step }.json'


def list_training_steps(method: str) -> list[str]:
    """
    List the steps of a method having a training file.

    Returns:
        Step names sorted alphabetically, empty without any file.

    """
    return sorted(
        path.stem for path in (TRAININGS_DIRECTORY / method).glob('*.json')
    )


def load_trainings(method: str, step: str) -> Trainings:
    """
    Load trainings from file for given method and step.

    Returns:
        Trainings object containing all training data for the method/step,
        with methods to add new timings and serialize back to JSON.

    """
    source = trainings_path(method, step)
    source.parent.mkdir(parents=True, exist_ok=True)

    if not source.exists():
        return Trainings(method=method, step=step, cases={})

    with source.open('r', encoding='utf-8') as fd:
        raw_data: dict[str, CaseTrainingData] = json.load(fd)

    return trainings_from_data(method, step, raw_data)


def read_trainings(method: str, step: str) -> Trainings | None:
    """
    Read trainings for display, without side effect nor failure.

    Unlike load_trainings, nothing is created on disk, and a file that
    cannot be read — missing, or truncated by a training session
    writing it at the same time — is reported as None instead of
    raising.

    Returns:
        Trainings of the method/step, or None when unavailable.

    """
    source = trainings_path(method, step)

    try:
        with source.open('r', encoding='utf-8') as fd:
            raw_data: dict[str, CaseTrainingData] = json.load(fd)
        return trainings_from_data(method, step, raw_data)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def save_trainings(trainings: Trainings) -> bool:
    """
    Save trainings to file for given method and step.

    Returns:
        True if save was successful.

    """
    source_directory = TRAININGS_DIRECTORY / trainings.method
    source_directory.mkdir(parents=True, exist_ok=True)

    source = source_directory / f'{ trainings.step }.json'

    data = trainings.as_save()

    dumped = json.dumps(data, indent=1, sort_keys=True)

    write_atomically(source, dumped)

    return True


def load_scrambles(path: Path) -> list[Algorithm]:
    """
    Load scrambles from a file.

    Supports two formats:
    - term-timer format: "Scramble #1: MOVES // HTM"
    - Plain format: "MOVES" (one per line)

    Args:
        path: Path to the file containing scrambles.

    Returns:
        List of Algorithm objects parsed from the file.

    """
    scrambles: list[Algorithm] = []

    if not path.exists():
        return scrambles

    content = path.read_text(encoding='utf-8')

    for raw_line in content.splitlines():
        line = raw_line.strip()

        if not line:
            continue

        moves_str = line
        matching = SCRAMBLE_LINE.match(line)
        if matching:
            moves_str = matching.group(1).strip()

        try:
            algorithm = parse_moves(moves_str, trust_input=False)
            scrambles.append(algorithm)
        except InvalidMoveError:
            continue

    return scrambles
