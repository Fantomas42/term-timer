"""
Solves put together from files the user names, and handed back.

``import`` reads the export of another timer, ``merge`` several session
files. Neither writes anything: the command shows the solves, spelled as
a session file. A question names the files, on this machine, instead of
carrying them: an export of many solves would not fit in a frame, and
reading one would hold the moves of a solve under way.

An answer has as many solves as fit in a page. They are all converted
again for the next one, and a digest tells whether the files changed in
between.
"""
import json
import operator
from collections.abc import Callable
from hashlib import blake2s
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Final

from cubing_algs.exceptions import CubingAlgsError

from term_timer.daemon.storage import StorageError
from term_timer.importers import Importer
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import ProtocolError

if TYPE_CHECKING:
    from term_timer.solve import SolveData

# Characters of the solves of one answer. Sending it takes its time from
# the moves: the bigger, the longer
PAGE_WEIGHT: Final = 2 * 1024 * 1024

IMPORT_QUERY: Final = 'solves.import'

# What reading a file that is not what it should be may raise
MALFORMED: Final = (
    ValueError, KeyError, IndexError, TypeError, AttributeError,
    CubingAlgsError,
)


def read_path(text: str) -> Path:
    """
    Read the name of a file.

    Args:
        text: What the client says.

    Returns:
        The file.

    Raises:
        BadRequestError: The daemon does not run where the client does,
            it cannot know which file is meant.

    """
    path = Path(text)
    if not path.is_absolute() or '\0' in text:
        msg = f'{ text[:120]!r } is not an absolute path'
        raise BadRequestError(msg)

    return path


def read_conversion(command: str, args: Fields) -> dict[str, Any]:
    """
    Read what is to be converted.

    Args:
        command: Name of the question.
        args: What the client says.

    Returns:
        The files, and the first solve wanted.

    """
    names = (
        [args.text('path')] if command == IMPORT_QUERY
        else args.texts('paths')
    )

    return {
        'paths': [read_path(name) for name in names],
        'offset': args.integer('offset', 0, 0),
    }


def page(solves: 'list[SolveData]', offset: int) -> dict[str, Any]:
    """
    Cut a page of solves.

    Args:
        solves: All of them.
        offset: How many the client has already.

    Returns:
        The next ones, how many there are, and what tells these solves
        from others.

    """
    texts = [json.dumps(solve) for solve in solves]
    digest = blake2s(digest_size=8)
    for text in texts:
        digest.update(text.encode())

    weight = 0
    end = offset
    while end < len(texts) and (
            end == offset or weight + len(texts[end]) <= PAGE_WEIGHT
    ):
        weight += len(texts[end])
        end += 1

    return {
        'total': len(solves),
        'digest': digest.hexdigest(),
        'solves': solves[offset:end],
    }


def import_solves(_solves: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Convert the export of another timer.

    Returns:
        Its solves, oldest first, and whether it is one we know.

    Raises:
        ProtocolError: The file is not there.
        BadRequestError: It is not what it seems.
        StorageError: It cannot be read.

    """
    source = args['paths'][0]
    try:
        solves = Importer().read_file(source)
    except FileNotFoundError as error:
        msg = f'No file { source }'
        raise ProtocolError(ErrorCode.NOT_FOUND, msg) from error
    except OSError as error:
        msg = f'{ source.name } cannot be read: { error }'
        raise StorageError(msg) from error
    except MALFORMED as error:
        msg = f'{ source.name } is not a valid export: { error!r }'
        raise BadRequestError(msg) from error

    return {
        'recognised': solves is not None,
        **page(solves or [], args['offset']),
    }


def merge_sessions(_solves: Path, args: dict[str, Any]) -> dict[str, Any]:
    """
    Put the solves of several files together.

    Two solves of the same date count once, the last one read staying.

    Returns:
        The solves, oldest first, and the ranks of the files that are
        not there.

    Raises:
        StorageError: A file is there, and is not one of solves.

    """
    kept: dict[int, SolveData] = {}
    missing = []

    for rank, path in enumerate(args['paths']):
        if not path.exists():
            missing.append(rank)
            continue
        try:
            for solve in json.loads(path.read_text(encoding='utf-8')):
                kept[solve['date']] = solve
        except (OSError, *MALFORMED) as error:
            msg = f'{ path.name } cannot be read: { error!r }'
            raise StorageError(msg) from error

    return {
        'missing': missing,
        **page(
            sorted(kept.values(), key=operator.itemgetter('date')),
            args['offset'],
        ),
    }


CONVERSIONS: Final[dict[
    str, Callable[[Path, dict[str, Any]], dict[str, Any]],
]] = {
    IMPORT_QUERY: import_solves,
    'sessions.merge': merge_sessions,
}
