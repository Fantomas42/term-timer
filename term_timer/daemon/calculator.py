"""
Computations of the daemon, out of the way of the solves.

A question may take a second of work, and a thread would not do: Python
runs one of them at a time, and a move would wait for its turn. Each
question is therefore computed by a process of its own, politer than the
daemon, forked from a server that has loaded the code once and for all.

Nothing is kept from one question to the next: a process reads the files
as they are now, and there is no cache to be wrong. It dies with its
answer, or before when nobody waits for it any more.
"""
import asyncio
import json
import logging
import multiprocessing
import os
import signal
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from multiprocessing.connection import Connection
from multiprocessing.connection import wait
from multiprocessing.context import BaseContext
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Final

from term_timer import aggregator
from term_timer.daemon.queries import QUERIES
from term_timer.daemon.queries import Query
from term_timer.daemon.settings import constants
from term_timer.daemon.settings import replace_constants
from term_timer.daemon.storage import StorageError
from term_timer.protocol.frames import MAX_FRAME
from term_timer.protocol.frames import ErrorCode
from term_timer.protocol.frames import ProtocolError

if TYPE_CHECKING:
    from multiprocessing.process import BaseProcess

logger = logging.getLogger(__name__)

# Questions answered at once, the next ones waiting for their turn
SIMULTANEOUS: Final = 3

# Processes sharing the analysis of many solves, for one question asked
# during a session. All the questions together leave a quarter of the
# machine to the solves
HELPERS: Final = max(1, (os.cpu_count() or 1) // 4)

# Politeness of a computation: the daemon and the clients come first
NICENESS: Final = 10

# What a frame says around an answer
ENVELOPE: Final = 1024

ANSWER: Final = 'answer'

BUG: Final = 'bug'


def spell_answer(query: Query, directory: Path) -> tuple[str, str]:
    """
    Answer a question.

    The answer is spelled here, for the daemon to have nothing more to
    do with it than sending it.

    Args:
        query: The question.
        directory: Where the session files are.

    Returns:
        ``answer`` and its text, or an error code and its message, or
        ``bug`` and its trace.

    """
    try:
        text = json.dumps(
            QUERIES[query.command](directory, query.args),
            separators=(',', ':'), allow_nan=False,
        )
    except StorageError as error:
        return ErrorCode.STORAGE_FAILED, str(error)
    except ProtocolError as error:
        return error.code, str(error)
    except Exception:  # ruff: ignore[catch-exception-or-base-exception]
        return BUG, traceback.format_exc()

    if len(text) > MAX_FRAME - ENVELOPE:
        return ErrorCode.TOO_LARGE, (
            f'The answer weighs { len(text) } bytes, ask for less'
        )

    return ANSWER, text


def compute(
        sender: Connection,
        query: Query,
        directory: Path,
        values: dict[str, Any],
        *,
        sparing: bool,
) -> None:
    """
    Answer a question (process of its own).

    Args:
        sender: Where the answer goes.
        query: The question.
        directory: Where the session files are.
        values: Constants of the configuration, those of the daemon.
        sparing: Whether the machine is needed by someone else.

    """
    if hasattr(os, 'setpgid'):
        # Its own helpers leave with it, and have its code already
        os.setpgid(0, 0)
        os.nice(NICENESS)
        multiprocessing.set_start_method('fork', force=True)

    if sparing:
        aggregator.PROCESSES = HELPERS
    replace_constants({**values, **query.constants})

    # Nobody listens any more
    with suppress(BrokenPipeError):
        sender.send(spell_answer(query, directory))


class Calculation:
    """A question being answered, that can be given up."""

    def __init__(
            self, context: BaseContext, query: Query, directory: Path,
            *, sparing: bool,
    ) -> None:
        """
        Prepare the computation, not started yet.

        Args:
            context: How processes are made.
            query: The question.
            directory: Where the session files are.
            sparing: Whether a session is under way.

        """
        self.context = context
        self.sparing = sparing
        self.query = query
        self.directory = directory
        self.values = constants()
        self.process: BaseProcess | None = None
        self.given_up = False

    def run(self) -> str:
        """
        Compute the answer (thread of its own, that only waits).

        Returns:
            The text of the answer.

        Raises:
            ProtocolError: There is none.

        """
        if self.given_up:
            raise ProtocolError(ErrorCode.INTERNAL, 'Given up')

        receiver, sender = self.context.Pipe(duplex=False)
        process: BaseProcess = self.context.Process(  # type: ignore[attr-defined]
            target=compute,
            args=(sender, self.query, self.directory, self.values),
            kwargs={'sparing': self.sparing},
        )
        process.start()
        sender.close()
        self.process = process
        if self.given_up:
            # Given up while it was starting
            self.kill()

        code, text = BUG, 'The computation died'
        with receiver, suppress(EOFError, ConnectionError):
            # Its helpers hold the pipe too: its own end counts as well
            if receiver in wait([receiver, process.sentinel]):
                code, text = receiver.recv()
        # Its helpers do not outlive it, however it ended
        self.kill()
        process.join()
        self.process = None

        if code == ANSWER:
            return str(text)

        if code == BUG:
            if not self.given_up:
                logger.error('Bug in %s: %s', self.query.command, text)
            raise ProtocolError(
                ErrorCode.INTERNAL, text.strip().splitlines()[-1],
            )

        raise ProtocolError(code, text)

    def give_up(self) -> None:
        """Stop working for nobody."""
        self.given_up = True
        self.kill()

    def kill(self) -> None:
        """Leave nothing of the process, nor of its helpers."""
        process = self.process
        if process is None or not process.pid:
            return

        if hasattr(os, 'killpg'):
            # Not a group yet when it has just started, and nobody left to
            # kill in it once it is over, which macOS calls a refusal
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
        with suppress(ProcessLookupError):
            process.kill()


class Calculator:
    """Whoever answers the questions, several at once."""

    def __init__(self, directory: Path) -> None:
        """
        Prepare to answer.

        Args:
            directory: Where the session files are.

        """
        self.directory = directory
        self.calculations: set[Calculation] = set()
        self.waiters = ThreadPoolExecutor(SIMULTANEOUS, 'daemon-query')
        methods = multiprocessing.get_all_start_methods()
        self.context = multiprocessing.get_context(
            'forkserver' if 'forkserver' in methods else 'spawn',
        )

    def warm_up(self) -> None:
        """
        Load the code of the computations, without waiting for it.

        Done as the daemon starts, for its answers to come from the code
        it runs, whatever the files become.
        """
        if self.context.get_start_method() == 'forkserver':
            from multiprocessing import forkserver  # ruff: ignore[import-outside-top-level]

            self.context.set_forkserver_preload([__name__])
            self.waiters.submit(forkserver.ensure_running)

    async def answer(self, query: Query, *, sparing: bool) -> str:
        """
        Answer a question.

        Cancelled, it stops the computation.

        Args:
            query: The question.
            sparing: Whether a session is under way, whose moves come
                before any answer.

        Returns:
            The text of the answer.

        """
        calculation = Calculation(
            self.context, query, self.directory, sparing=sparing,
        )
        self.calculations.add(calculation)
        try:
            return await asyncio.get_running_loop().run_in_executor(
                self.waiters, calculation.run,
            )
        finally:
            self.calculations.discard(calculation)
            calculation.give_up()

    def close(self) -> None:
        """Leave, giving up the computations under way."""
        for calculation in self.calculations:
            calculation.give_up()
        self.waiters.shutdown()
