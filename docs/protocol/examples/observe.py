"""
Watch the solves going by, one line each time something happens.

An observer pilots nothing and can break nothing. It never starts the
daemon: it waits for it, for days if need be, and finds it again when it
comes back.

    python observe.py

Needs Python 3.12 and ``websockets`` 16 or later.
"""
# ruff: file-ignore[implicit-namespace-package, print]
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from websockets.exceptions import ConnectionClosed
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

VERSION = 2
MAX_FRAME = 16 * 1024 * 1024
BAD_VERSION = 4426

LOOK_DELAY = 0.5
MAX_RETRY_DELAY = 30.0


def read_address() -> tuple[int, str] | None:
    """
    Read where the daemon listens, again before every connection.

    Returns:
        Its port and its token, None when it is not there.

    """
    home = os.getenv('TERM_TIMER_HOME') or Path.home() / '.term_timer'
    try:
        text = (Path(home) / 'daemon.json').read_text(encoding='utf-8')
        address = json.loads(text)
        return int(address['port']), str(address['token'])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def show(event: dict[str, Any]) -> None:
    """
    Print an event, or nothing when it is of no interest here.

    Ignoring the topics it does not know is an obligation of a client:
    the protocol grows by adding some.
    """
    data = event['data']

    match event['topic']:
        case 'session.state':
            text = data['state']
        case 'session.solve':
            # The two seconds of a +2 are not in the time
            text = (
                f'solve #{ data["counter"] } of { data["session"] }: '
                f'{ data["time"] / 1e9:.2f} s { data["flag"] }'
            )
        case 'session.cancel':
            text = f'attempt cancelled, { data["reason"] }'
        case 'session.end':
            text = f'end of the session, { data["reason"] }'
        case _:
            return

    print(f'{ event["sid"] } { event["src"] }: { text }'.rstrip(), flush=True)


def listen(port: int, token: str) -> None:
    """
    Stay with a daemon until the connection ends.

    An error raised from here means that no daemon answered. Once it
    did, its end is no error.
    """
    with connect(
        f'ws://127.0.0.1:{ port }/',
        # Never a proxy between a machine and itself: it would see the
        # token go by
        proxy=None,
        compression=None,
        max_size=MAX_FRAME,
    ) as socket:
        socket.send(json.dumps({
            'type': 'hello',
            'v': VERSION,
            'client': {'name': 'observe', 'version': '1'},
            'token': token,
            'topics': ['session.'],
        }))
        welcome = json.loads(socket.recv(timeout=5))
        print('Connected', flush=True)

        # A snapshot is the last event of each topic carrying a state:
        # unfolded, arriving late is no case of its own
        for session in welcome['sessions']:
            for topic, data in session['snapshot'].items():
                show({**session, 'topic': topic, 'data': data})

        try:
            for text in socket:
                frame = json.loads(text)
                if frame['type'] == 'event':
                    show(frame)
        except ConnectionClosed:
            # Too slow, or the daemon was killed: the next welcome tells
            # how things stand
            pass

    print('The daemon is gone', flush=True)


def main() -> None:
    """Follow the daemon, and the next one."""
    failed: tuple[int, str] | None = None
    delay = LOOK_DELAY
    retry_at = 0.0
    print('Waiting for the daemon', flush=True)

    while True:
        address = read_address()

        # A daemon killed leaves its file behind, and its port may be
        # given to another program: an address that failed is tried less
        # and less, until the file changes
        if address and (address != failed or time.monotonic() >= retry_at):
            try:
                listen(*address)
                failed = None
            except (OSError, WebSocketException, ValueError) as error:
                if (
                        isinstance(error, ConnectionClosed)
                        and error.rcvd
                        and error.rcvd.code == BAD_VERSION
                ):
                    sys.exit(
                        f'The daemon does not speak version { VERSION }',
                    )

                delay = (
                    min(delay * 2, MAX_RETRY_DELAY)
                    if address == failed else LOOK_DELAY
                )
                failed = address
                retry_at = time.monotonic() + delay

        time.sleep(LOOK_DELAY)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print()
