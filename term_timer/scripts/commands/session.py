"""Shared plumbing of the training commands."""
import time
from argparse import Namespace
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from term_timer.exceptions import SESSION_ERRORS
from term_timer.formatter import format_time
from term_timer.interface import SolveInterface
from term_timer.interface.console import console
from term_timer.wakelock import keep_awake


@dataclass
class SessionOutcome:
    """The exit code the session ends on, and what it produced."""

    code: int = 0
    attempts: int = 0


@asynccontextmanager
async def solve_session(
        instance: SolveInterface,
        options: Namespace,
) -> AsyncIterator[SessionOutcome]:
    """
    Hold the Bluetooth connection around the loop of a solving command.

    The cube is connected on entry when the command asks for it or
    replays a solve file, and disconnected on exit whatever happens.
    An unusable algorithm, case or cube state ends the session on the
    exit code carried by the yielded outcome, every other exception
    propagating untouched.

    Commands that never accept --replay leave bluetooth_replay unset,
    so the connection there falls back on the --bluetooth flag alone.

    Solving on a smart cube produces no keyboard nor mouse event, so the
    session also holds a wake lock: without it the screen blanks and the
    machine suspends in the middle of a session. A system offering no
    usable inhibitor is not an error, the session simply runs without.

    The time spent in the session is measured from the connected cube on,
    the pairing of a cube being a wait, not practice, and printed on the
    way out as long as the command counted an attempt: a session left
    right away has no duration worth reading.

    Yields:
        The outcome carrying the exit code the command returns and the
        count of the attempts it recorded.

    """
    if options.bluetooth or instance.bluetooth_replay is not None:
        await instance.bluetooth_connect(
            options.bluetooth,
            use_gyroscope=options.use_gyroscope,
        )

    outcome = SessionOutcome()
    started_at = time.monotonic_ns()

    try:
        with keep_awake():
            yield outcome
    except SESSION_ERRORS as error:
        console.print('😱', str(error), style='warning')
        outcome.code = 1
    finally:
        if outcome.attempts:
            elapsed_ns = time.monotonic_ns() - started_at
            console.print(
                '⏳ [title]Session duration[/title] '
                f'[time]{ format_time(elapsed_ns, allow_dnf=False) }[/time]',
            )

        if instance.bluetooth_interface:
            await instance.bluetooth_disconnect()
