"""
Time one solve on the keyboard, the daemon deciding of everything.

The client shows, and dates the keys. It never computes the time nor
guesses what comes next: ``accepts`` tells it.

    python pilot.py          # a free play, nothing is written
    python pilot.py --save   # written in the session "example"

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
from websockets.sync.client import ClientConnection
from websockets.sync.client import connect

VERSION = 2
MAX_FRAME = 16 * 1024 * 1024

SETTLE = 'attempt.settle'

# What to ask the player before each command
PROMPTS = {
    'attempt.scrambled': 'Scramble the cube, then press Enter ',
    'attempt.start': 'Press Enter to start ',
    'attempt.stop': 'Press Enter to stop ',
}


class RefusedError(Exception):
    """What the daemon answers instead of ``ok``."""

    def __init__(self, code: str, message: str) -> None:
        """Keep the code, the one part a program may rely on."""
        super().__init__(f'{ code }: { message }')
        self.code = code


class Pilot:
    """The client commanding a session."""

    def __init__(self, socket: ClientConnection) -> None:
        """Prepare a pilot, its connection already welcomed."""
        self.socket = socket
        self.number = 0
        self.accepts: dict[str, list[str]] = {}
        self.ended = False

    def read(self) -> dict[str, Any]:
        """
        Read one frame, and act on it when it is an event.

        Returns:
            The frame.

        """
        frame: dict[str, Any] = json.loads(self.socket.recv())
        if frame['type'] == 'event':
            self.handle(frame['topic'], frame['data'])

        return frame

    def handle(self, topic: str, data: dict[str, Any]) -> None:
        """Learn, or show, what the daemon decided."""
        match topic:
            case 'session.scramble':
                print(f'Scramble: { data["scramble"] }')
            case 'session.state':
                self.accepts = data['accepts']
            case 'session.result':
                print(f'Time: { data["time"] / 1e9:.2f} s { data["flag"] }')
            case 'session.cancel':
                print(f'Cancelled, { data["reason"] }')
            case 'session.end':
                self.ended = True
                print(f'End of the session, { data["reason"] }')

    def request(self, command: str, **args: object) -> None:
        """
        Ask for something, and wait for the answer.

        Every event published before the answer comes before it: once
        it is there, ``accepts`` is up to date.

        Raises:
            RefusedError: The daemon refuses.

        """
        self.number += 1
        self.socket.send(json.dumps({
            'type': 'request', 'id': self.number,
            'command': command, 'args': args,
        }))

        while True:
            frame = self.read()
            if frame['type'] == 'response' and frame['id'] == self.number:
                break

        if 'error' in frame:
            error = frame['error']
            raise RefusedError(error['code'], error['message'])

    def step(self) -> None:
        """Do the next thing the daemon takes, or wait for one."""
        if SETTLE in self.accepts:
            verdicts = self.accepts[SETTLE]
            verdict = input(f'{ ", ".join(verdicts) }? [save] ').strip()
            if verdict in {'', *verdicts}:
                self.request(SETTLE, verdict=verdict or 'save', then='next')
            return

        for command, prompt in PROMPTS.items():
            if command in self.accepts:
                input(prompt)
                # Dated at once, on a clock nobody sets: the daemon only
                # subtracts, and the network is never part of the time
                clock = time.monotonic_ns()
                if command == 'attempt.start':
                    self.request(command, clock=clock, cause='key')
                else:
                    self.request(command, clock=clock)
                return

        self.read()

    def go_on(self) -> None:
        """
        Do the next thing, unless it is too late for it.

        Raises:
            RefusedError: The daemon refuses for good.

        """
        try:
            self.step()
        except RefusedError as error:
            # The attempt moved on meanwhile: ``accepts`` says where to
            if error.code != 'wrong_state':
                raise

    def play(self, *, save: bool) -> None:
        """
        Open a session of one solve, and go through it.

        Refused for good, it ends on the ``RefusedError``.
        """
        self.request('session.open', kind='solve', options={
            'session': 'example',
            'free_play': not save,
            'solves': 1,
            # An inspection would be ours to time
            'countdown': 0,
        })
        try:
            while not self.ended:
                self.go_on()
        except (KeyboardInterrupt, EOFError):
            # Without it the session would wait a minute for its pilot
            print()
            self.request('session.close')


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


def main() -> None:
    """Connect, and play."""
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
                'client': {'name': 'pilot', 'version': '1'},
                'token': token,
                # The events of a session one pilots come anyway
                'topics': [],
            }))
            socket.recv(timeout=5)
            Pilot(socket).play(save='--save' in sys.argv[1:])
    except RefusedError as error:
        sys.exit(str(error))
    except ConnectionClosed as error:
        sys.exit(f'The daemon closed the connection: { error }')
    except (OSError, ValueError, KeyError):
        sys.exit(
            'No daemon answers, run: term-timer daemon start',
        )


if __name__ == '__main__':
    main()
