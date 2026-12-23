"""
Ask the daemon for the figures of your 3x3x3 solves.

A client that only asks questions follows no topic: it connects, asks,
reads the answer and leaves.

    python ask.py                   # every session
    python ask.py default morning   # these ones

Needs Python 3.12 and ``websockets`` 16 or later.
"""
# ruff: file-ignore[implicit-namespace-package, print]
import json
import os
import sys
from pathlib import Path
from typing import Any

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import ClientConnection
from websockets.sync.client import connect

VERSION = 2
MAX_FRAME = 16 * 1024 * 1024


class RefusedError(Exception):
    """What the daemon answers instead of ``ok``."""


def read_address() -> tuple[int, str]:
    """
    Read where the daemon listens.

    Returns:
        Its port and its token.

    """
    home = os.getenv('TERM_TIMER_HOME') or Path.home() / '.term_timer'
    text = (Path(home) / 'daemon.json').read_text(encoding='utf-8')
    address = json.loads(text)

    return int(address['port']), str(address['token'])


def ask(
        socket: ClientConnection, number: int, command: str,
        args: dict[str, Any],
) -> dict[str, Any]:
    """
    Ask one question, and wait for its answer.

    Args:
        socket: The connection, already welcomed.
        number: What tells this question from the others.
        command: Its name.
        args: Its arguments.

    Returns:
        What the daemon answers.

    Raises:
        RefusedError: It answers with an error.

    """
    socket.send(json.dumps({
        'type': 'request', 'id': number, 'command': command, 'args': args,
    }))

    # Other frames may come first: the ``daemon.*`` events are for
    # everyone, whatever the topics
    while True:
        frame = json.loads(socket.recv())
        if frame['type'] == 'response' and frame['id'] == number:
            break

    if 'error' in frame:
        error = frame['error']
        # The code is for programs, the message for people
        msg = f'{ error["code"] }: { error["message"] }'
        raise RefusedError(msg)

    answer: dict[str, Any] = frame['ok']

    return answer


def spell(duration: int | None) -> str:
    """
    Spell a duration, which is never a plain number of seconds.

    Args:
        duration: Nanoseconds, 0 for a DNF, None without enough solves.

    Returns:
        What to show.

    """
    if duration is None:
        return 'not enough solves'
    if duration == 0:
        return 'DNF'

    return f'{ duration / 1e9:.2f} s'


def main() -> None:
    """Ask, and print."""
    try:
        port, token = read_address()
        with connect(
            f'ws://127.0.0.1:{ port }/',
            # Never a proxy between a machine and itself: it would see
            # the token go by
            proxy=None,
            compression=None,
            max_size=MAX_FRAME,
        ) as socket:
            socket.send(json.dumps({
                'type': 'hello',
                'v': VERSION,
                'client': {'name': 'ask', 'version': '1'},
                'token': token,
                'topics': [],
            }))
            socket.recv(timeout=5)
            stats = ask(socket, 1, 'stats.get', {'sessions': sys.argv[1:]})
    except RefusedError as error:
        sys.exit(str(error))
    except ConnectionClosed as error:
        sys.exit(f'The daemon closed the connection: { error }')
    except (OSError, ValueError, KeyError):
        sys.exit(
            'No daemon answers, run: term-timer daemon start',
        )

    # Without any solve every figure is 0, which would read as a DNF
    if not stats['total']:
        print('No solve')
        return

    print(f'Solves    : { stats["total"] }, { stats["dnf"] } DNF')
    print(f'Mean      : { spell(stats["mean"]) }')
    print(f'Best      : { spell(stats["best"]) }')
    print(f'Best three: { spell(stats["mb3"]) }')
    for series in stats['series']:
        print(
            f'{ series["kind"] }{ series["size"] }'.ljust(10)
            + f': { spell(series["value"]) }, '
            f'best { spell(series["best"]) }',
        )


if __name__ == '__main__':
    main()
