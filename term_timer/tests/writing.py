"""The writings of the daemon without its door, for the pages."""
import json
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from typing import Any
from typing import cast
from unittest import TestCase
from unittest.mock import patch

from term_timer.client.writing import SolveWriter
from term_timer.client.writing import WritingError
from term_timer.client.writing import explain
from term_timer.constants import SOLVES_DIRECTORY
from term_timer.daemon.server import Daemon
from term_timer.daemon.server import DaemonOptions
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import ProtocolError
from term_timer.solve import Solve

if TYPE_CHECKING:
    from term_timer.daemon.settings import SettingsReader
    from term_timer.hosting.clients import Client


def save_solves(
        cube: int, session: str, solves: list[Solve],
        directory: Path = SOLVES_DIRECTORY,
) -> None:
    """Write a session file, spelled as term-timer spells it."""
    size = f'{ cube }x{ cube }x{ cube }'
    suffix = f'-{ session }' if session not in {'', 'default'} else ''

    (directory / f'{ size }{ suffix }.json').write_text(
        json.dumps([solve.as_save for solve in solves], indent=1), 'utf-8',
    )


def write_in_process(case: TestCase, solves: Path) -> None:
    """
    Have the changes of a test done by a daemon that listens to nobody.

    Everything is the real one but the connection: what is asked still
    goes through JSON, both ways.

    Args:
        case: The test, whose end puts the connection back.
        solves: Where the session files are.

    """
    async def converse(
            _writer: SolveWriter, command: str, args: dict[str, Any],
    ) -> None:
        daemon = Daemon(
            cast('SettingsReader', SimpleNamespace()),
            DaemonOptions(home=solves, solves=solves),
        )
        try:
            await daemon.execute(
                cast('Client', SimpleNamespace(party='test')),
                Fields(json.loads(json.dumps(
                    {'command': command, 'args': args},
                ))),
            )
        except ProtocolError as error:
            raise WritingError(*explain(error)) from error
        finally:
            daemon.worker.shutdown()
            daemon.calculator.close()

    patcher = patch.object(SolveWriter, 'converse', converse)
    patcher.start()
    case.addCleanup(patcher.stop)
