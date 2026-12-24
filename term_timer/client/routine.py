"""
A routine: sessions chained in one terminal, on one cube.

Nothing is decided nor written here: a step is the client of its command,
given the cube of the routine.
"""
import asyncio
import sys
import time
from functools import partial
from typing import TYPE_CHECKING

from term_timer.client.cube import CubeSource
from term_timer.client.drill import DrillClient
from term_timer.client.race import DailyClient
from term_timer.client.race import GhostClient
from term_timer.client.request import drill_request
from term_timer.client.request import parse_date
from term_timer.client.request import race_request
from term_timer.client.request import session_request
from term_timer.client.request import training_request
from term_timer.client.solve import SolveClient
from term_timer.client.terminal import HeldTerminal
from term_timer.client.train import TrainClient
from term_timer.config import CubeDevice
from term_timer.exceptions import SESSION_ERRORS
from term_timer.exceptions import CubeDisconnectedError
from term_timer.formatter import format_time
from term_timer.formatter import plural
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.screens.notice import notice
from term_timer.interface.screens.notice import remark
from term_timer.interface.screens.routines import StepRow
from term_timer.interface.screens.routines import draw_step
from term_timer.interface.screens.routines import plain_step
from term_timer.routine import SessionConfig
from term_timer.routine import drill_options
from term_timer.routine import step_options
from term_timer.routine import training_options
from term_timer.wakelock import keep_awake

if TYPE_CHECKING:
    from collections.abc import Callable

    from rich.text import Text

    from term_timer.client.keyboard import Key
    from term_timer.interface.design.theme import TerminalTheme


def build_solve_client(
        session_config: SessionConfig, cube: CubeSource,
) -> SolveClient:
    """
    Build the client of a solving step.

    Args:
        session_config: The step.
        cube: The cube of the routine.

    Returns:
        The client.

    """
    options = step_options(session_config)

    return SolveClient(options, {
        **session_request(options, session_config.get('session', ''), []),
        'routine': True,
    }, cube=cube)


def build_daily_client(
        session_config: SessionConfig, cube: CubeSource,
) -> SolveClient:
    """
    Build the client of a daily step.

    The step races the scramble of the day, or the one of the ``date`` it
    names, so that a daily missed the day before can still be caught up
    from inside a routine.

    Args:
        session_config: The step.
        cube: The cube of the routine.

    Returns:
        The client.

    """
    options = step_options(session_config)
    day = parse_date(session_config.get('date', '')).isoformat()

    return DailyClient(
        options, race_request(options, date=day, routine=True), cube,
    )


def build_ghost_client(
        session_config: SessionConfig, cube: CubeSource,
) -> SolveClient:
    """
    Build the client of a ghost step.

    The raced scramble is named by its key, and by its key only: a
    routine file is replayed for weeks, where the rank of a solve shifts
    with any deletion or import, and the routine would then silently race
    another scramble.

    Args:
        session_config: The step.
        cube: The cube of the routine.

    Returns:
        The client.

    """
    options = step_options(session_config)

    return GhostClient(options, race_request(
        options,
        reference=str(session_config.get('reference', '')),
        routine=True,
    ), cube)


def build_train_client(
        session_config: SessionConfig, cube: CubeSource,
) -> SolveClient:
    """
    Build the client of a training step.

    Args:
        session_config: The step.
        cube: The cube of the routine.

    Returns:
        The client.

    """
    options = training_options(session_config)

    return TrainClient(
        options, {**training_request(options), 'routine': True}, cube=cube,
    )


def build_drill_client(
        session_config: SessionConfig, cube: CubeSource,
) -> SolveClient:
    """
    Build the client of a drill step.

    Args:
        session_config: The step.
        cube: The cube of the routine.

    Returns:
        The client.

    """
    options = drill_options(session_config)

    return DrillClient(
        options, {**drill_request(options), 'routine': True}, cube=cube,
    )


CLIENTS: 'dict[str, Callable[[SessionConfig, CubeSource], SolveClient]]' = {
    'solve': build_solve_client,
    'daily': build_daily_client,
    'ghost': build_ghost_client,
    'train': build_train_client,
    'drill': build_drill_client,
}


class RoutineRunner:
    """
    The steps of a routine, one after the other.

    The terminal is held once for all of them: the keys and the bottom of
    the screen are those of the step under way.
    """

    def __init__(
            self,
            sessions: list[SessionConfig],
            device: CubeDevice | None,
            *,
            use_gyroscope: bool | None = None,
    ) -> None:
        """
        Prepare a routine.

        Args:
            sessions: The steps.
            device: The cube to look for, None to do without one.
            use_gyroscope: The gyroscope setting to force on the driver,
                or None to leave the choice to the cube.

        """
        self.sessions = sessions
        self.device = device
        self.use_gyroscope = use_gyroscope
        self.cube = CubeSource()
        # The step under way, or the last one
        self.client: SolveClient | None = None

    # The terminal

    def on_typed(self, key: 'Key') -> None:
        """
        Give a key to the step under way.

        Args:
            key: The key, dated.

        """
        if self.client is not None:
            self.client.on_typed(key)

    def draw_footer(self, theme: 'TerminalTheme', width: int) -> 'list[Text]':
        """
        Draw the keys and the status bar of the step under way.

        Args:
            theme: The theme to take the colours from.
            width: Columns of the terminal.

        Returns:
            The lines, none before the first step.

        """
        return self.client.footer.draw(theme, width) if self.client else []

    def draw_question(
            self, theme: 'TerminalTheme', width: int,
    ) -> 'list[Text]':
        """
        Draw the keys of what the step asks, the terminal being too low.

        Args:
            theme: The theme to take the colours from.
            width: Columns of the terminal.

        Returns:
            The lines, none when nothing is asked.

        """
        return (
            self.client.footer.draw_question(theme, width)
            if self.client else []
        )

    # From the first step to the last

    async def run(self) -> int:
        """
        Go through the steps, and give the terminal back.

        Returns:
            Exit code (0 for success).

        Raises:
            CancelledError: On a Ctrl+C, the step being closed.

        """
        if not sys.stdin.isatty():
            SCREEN.present(*notice('bad', 'A routine needs a terminal.'))
            return 1

        terminal = HeldTerminal()
        try:
            with terminal.held(
                    self.on_typed,
                    SCREEN.session(self.draw_footer, self.draw_question),
            ):
                return await self.go_through()
        except asyncio.CancelledError:
            if not terminal.signal:
                raise
            return 128 + terminal.signal

    async def go_through(self) -> int:
        """
        Run the steps, then let the cube go whatever happens.

        The cube is looked for once, by the first step, then handed over
        from one step to the next. A step that cannot be run stops the
        whole routine, having said why.

        Returns:
            Exit code (0 for success).

        """
        try:
            return await self.run_steps()
        except SESSION_ERRORS as error:
            SCREEN.present(*notice('bad', str(error)))
            return 1
        finally:
            await self.cube.leave()

    async def run_steps(self) -> int:
        """
        Run the steps in order, until one of them fails.

        A step left with ``q`` gives way to the next one. A routine is
        solved on a cube, producing no keyboard nor mouse event for as long
        as it lasts, so it holds a wake lock from end to end.

        Returns:
            Exit code (0 for success).

        """
        started_at = time.monotonic_ns()

        with keep_awake():
            for rank, session_config in enumerate(self.sessions, 1):
                code = await self.run_step(rank, session_config)
                if code:
                    return code

        elapsed_ns = time.monotonic_ns() - started_at
        duration = format_time(elapsed_ns, allow_dnf=False).strip()
        SCREEN.present(*remark(
            'good',
            '🏆 [bold text]Routine complete![/bold text] '
            f'[dim]{ plural(len(self.sessions), "step") } ·[/dim] '
            f'[bold text]{ duration }[/bold text]',
        ))

        return 0

    async def run_step(self, rank: int, session_config: SessionConfig) -> int:
        """
        Run a step.

        Args:
            rank: Its rank, from 1.
            session_config: The step.

        Returns:
            Exit code, anything but 0 ending the routine.

        """
        self.check_cube()

        kind = str(session_config.get('type', ''))
        total = len(self.sessions)
        if kind not in CLIENTS:
            self.present_step(StepRow(rank, total, kind))
            SCREEN.present(*notice('bad', f'Unknown session type: { kind }'))
            return 1

        client = CLIENTS[kind](session_config, self.cube)
        client.options.bluetooth = self.device
        client.options.use_gyroscope = self.use_gyroscope

        # All that is known goes to its bar before it takes the place of
        # the former one
        client.footer.tell(routine=f'{ rank }/{ total }')
        client.tell_session()
        client.tell_cube()
        self.client = client
        SCREEN.refresh()

        request = client.request
        self.present_step(StepRow(
            rank, total, kind,
            client.title or request.get('date') or request.get('reference', ''),
            request['solves'],
        ))

        code = await client.play()

        if client.waiting:
            # Left in front of a lost cube, not to go on without it
            self.check_cube()

        return code

    @staticmethod
    def present_step(step: StepRow) -> None:
        """
        Say which step starts.

        Args:
            step: The step.

        """
        SCREEN.present(partial(draw_step, step), partial(plain_step, step))

    def check_cube(self) -> None:
        """
        End the routine when its cube left, unless it was given up.

        Raises:
            CubeDisconnectedError: It did.

        """
        if self.cube.needed and not self.cube.connected:
            msg = 'The cube is gone, the routine ends with it.'
            raise CubeDisconnectedError(msg)
