"""
What a client may write: a change of a solve, or a solve of a battle.

The commands ``edit``, ``delete`` and ``battle`` and the pages of the web
server go through here: the daemon is the only one to write. A writing is
read and checked by the daemon, then done in its worker thread, after the
ones already asked for: two clients never write at once.
"""
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from typing import Final
from typing import NamedTuple
from typing import cast

from cubing_algs.constants import DEFAULT_CUBE_SIZE
from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube

from term_timer.constants import DNF
from term_timer.constants import PLUS_TWO
from term_timer.constants import SolveFlag
from term_timer.daemon.options import CUBE_SIZES
from term_timer.daemon.options import check_scramble
from term_timer.daemon.options import session_name
from term_timer.daemon.queries import SOLVED_KINDS
from term_timer.daemon.queries import read_choice
from term_timer.daemon.storage import SolveStore
from term_timer.daemon.storage import kind_directory
from term_timer.engine.events import TIMER_NAME
from term_timer.protocol.frames import CUBE_ROTATION_RE
from term_timer.protocol.frames import FACE_MOVE_RE
from term_timer.protocol.frames import MATCH_KIND
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import Kind
from term_timer.protocol.frames import ProtocolError
from term_timer.solve import Solve

FLAGS: Final = frozenset({'', DNF, PLUS_TWO})

# Moves of a solve, as they are stored
TIMED_MOVE: Final = (
    rf'(?:{ FACE_MOVE_RE.pattern }|{ CUBE_ROTATION_RE.pattern })@\d{{1,9}}'
)
TIMED_MOVES_RE: Final = re.compile(rf'{ TIMED_MOVE }(?: { TIMED_MOVE })*')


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
        directory=kind_directory(solves, kind),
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


def read_addition(args: Fields, solves: Path) -> Writing:
    """
    Read a solve made in a battle.

    The arena keeps nothing: the client of the player is the one who
    knows both the solve and the daemon.

    Args:
        args: What the client says.
        solves: Where the session files are.

    Returns:
        What writes it.

    Raises:
        BadRequestError: It is no solve.
        ProtocolError: It is for a session the daemon writes by itself.

    """
    if args.text('kind') != MATCH_KIND:
        msg = 'Only the solves of a battle are added, kind match'
        raise ProtocolError(ErrorCode.NOT_ALLOWED, msg)

    store = read_store(args, solves)
    told = Fields(args.data.get('solve'), 'solve')
    scramble = told.text('scramble')
    if not scramble.strip():
        msg = 'solve has no scramble'
        raise BadRequestError(msg)
    check_scramble(scramble, store.cube_size)
    moves = told.matching('moves', TIMED_MOVES_RE)

    solve = Solve(
        told.integer('date', minimum=1), told.integer('time', minimum=1),
        scramble, flag=read_flag(scramble, moves, store.cube_size),
        timer=TIMER_NAME, device=told.text('device', ''), moves=moves,
    )

    return Writing(store, lambda: store.receive(solve.as_save))


def read_flag(scramble: str, moves: str, cube_size: int) -> SolveFlag:
    """
    Tell what the moves of a solve lead to, whoever says otherwise.

    Args:
        scramble: The scramble.
        moves: The moves, as they are stored.
        cube_size: Size of the cube.

    Returns:
        A DNF unless they solve the cube.

    """
    cube = VCube(size=cube_size)
    cube.rotate(parse_moves(scramble))
    for move in parse_moves(moves):
        # The cube names its faces by itself, however it is held
        if not move.is_rotation_move:
            cube.rotate(str(move.untimed))

    return '' if cube.is_solved else DNF
