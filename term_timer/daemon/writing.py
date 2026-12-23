"""
What a client may change of the solves already written.

The commands ``edit`` and ``delete`` and the pages of the web server go
through here: the daemon is the only one to write. A writing is read and
checked by the daemon, then done in its worker thread, after the ones
already asked for: two clients never write at once.
"""
from collections.abc import Callable
from pathlib import Path
from typing import Any
from typing import Final
from typing import NamedTuple
from typing import cast

from cubing_algs.constants import DEFAULT_CUBE_SIZE

from term_timer.constants import DNF
from term_timer.constants import PLUS_TWO
from term_timer.constants import SolveFlag
from term_timer.daemon.options import CUBE_SIZES
from term_timer.daemon.options import session_name
from term_timer.daemon.queries import SOLVED_KINDS
from term_timer.daemon.queries import read_choice
from term_timer.daemon.storage import SolveStore
from term_timer.daemon.storage import kind_directory
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import Kind

FLAGS: Final = frozenset({'', DNF, PLUS_TWO})


class Writing(NamedTuple):
    """
    A change of a session file, read and checked.

    Attributes:
        store: The file.
        run: What does it, in the worker thread, and tells how many
            solves the file has then.

    """

    store: SolveStore
    run: Callable[[], int]


def read_store(args: Fields, solves: Path) -> SolveStore:
    """
    Read which session is written.

    Args:
        args: What the client says.
        solves: Where the session files are.

    Returns:
        Its file.

    """
    kind = read_choice(
        args, 'kind', Kind.SOLVE, SOLVED_KINDS.__contains__,
    )

    return SolveStore(
        args.integer('cube_size', DEFAULT_CUBE_SIZE, *CUBE_SIZES),
        session_name(args.text('session', '')),
        directory=kind_directory(solves, Kind(kind)),
    )


def read_edition(args: Fields, solves: Path) -> Writing:
    """
    Read a change of a flag, of a comment, or of both.

    Args:
        args: What the client says.
        solves: Where the session files are.

    Returns:
        What does it.

    Raises:
        BadRequestError: It changes nothing, or means nothing.

    """
    store = read_store(args, solves)
    number, date = args.integer('id'), args.integer('date')
    changes: dict[str, Any] = {
        name: args.text(name)
        for name in ('flag', 'comment') if name in args.data
    }
    if not changes:
        msg = 'Nothing to edit, neither flag nor comment'
        raise BadRequestError(msg)
    if changes.get('flag', '') not in FLAGS:
        msg = f'flag cannot be { changes["flag"][:20]!r }'
        raise BadRequestError(msg)

    return Writing(store, lambda: store.edit(
        number, date,
        flag=cast('SolveFlag | None', changes.get('flag')),
        comment=changes.get('comment'),
    ))


def read_deletion(args: Fields, solves: Path) -> Writing:
    """
    Read a deletion.

    Args:
        args: What the client says.
        solves: Where the session files are.

    Returns:
        What does it.

    """
    store = read_store(args, solves)
    number, date = args.integer('id'), args.integer('date')

    return Writing(store, lambda: store.delete(number, date))
