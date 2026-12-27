"""
Process of an arena, in the foreground.

Started by the client of the host, never by hand. It says where it
listens on its standard output, in one line of JSON that only the program
starting it reads, the token being in there; its log goes to the error
output.
"""
import argparse
import asyncio
import json
import logging
import signal
import sys

from term_timer.arena.server import Arena
from term_timer.arena.server import ArenaOptions
from term_timer.config import ASYNCIO_DEBUG
from term_timer.config import DEBUG
from term_timer.protocol.invitation import USUAL_PORT

logger = logging.getLogger('term_timer.arena')

FORMAT = '%(asctime)s %(levelname).1s %(name)-32s %(message)s'


def read_options(arguments: list[str]) -> ArenaOptions:
    """
    Read the command line.

    Args:
        arguments: What follows the name of the program.

    Returns:
        Where the arena is to be.

    """
    parser = argparse.ArgumentParser(prog='python -m term_timer.arena')
    parser.add_argument('--host', default=ArenaOptions.host)
    parser.add_argument('--port', type=int, default=USUAL_PORT)
    parser.add_argument('--address', default='')
    options = parser.parse_args(arguments)

    return ArenaOptions(
        host=options.host, port=options.port, address=options.address,
    )


async def serve(options: ArenaOptions) -> None:
    """
    Serve until the room closes, or a signal comes.

    Args:
        options: Where the arena is to be.

    """
    arena = Arena(options)
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, arena.ask_to_stop)

    await arena.start()
    print(json.dumps({  # ruff: ignore[print]
        'port': arena.port,
        'fingerprint': arena.certificate.fingerprint,
        'token': arena.token,
    }), flush=True)
    await arena.run()


def main() -> int:
    """
    Run an arena.

    Returns:
        The exit code.

    """
    options = read_options(sys.argv[1:])
    logging.basicConfig(
        level=logging.DEBUG if DEBUG else logging.INFO, format=FORMAT,
    )
    # At DEBUG, this library writes every frame down, tokens included
    logging.getLogger('websockets').setLevel(logging.WARNING)

    try:
        asyncio.run(serve(options), debug=ASYNCIO_DEBUG)
    except Exception:
        logger.exception('The arena crashed')
        return 1

    return 0


if __name__ == '__main__':
    sys.exit(main())
