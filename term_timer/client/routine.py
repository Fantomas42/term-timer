"""
A routine: sessions chained in one terminal, on one cube.

Nothing is decided nor written here. A step solved with the daemon is the
client of its command, and a drill still runs by itself, on the cube
lent for as long as it lasts.
"""
import time
from typing import TYPE_CHECKING

from term_timer.client.cube import CubeSource
from term_timer.client.race import DailyClient
from term_timer.client.race import GhostClient
from term_timer.client.request import parse_date
from term_timer.client.request import race_request
from term_timer.client.request import session_request
from term_timer.client.request import training_request
from term_timer.client.solve import SolveClient
from term_timer.client.train import TrainClient
from term_timer.config import CubeDevice
from term_timer.driller import Driller
from term_timer.exceptions import SESSION_ERRORS
from term_timer.exceptions import CubeDisconnectedError
from term_timer.formatter import format_time
from term_timer.interface.console import console
from term_timer.routine import SessionConfig
from term_timer.routine import build_drill_instance
from term_timer.routine import run_session
from term_timer.routine import step_options
from term_timer.routine import training_options
from term_timer.wakelock import keep_awake

if TYPE_CHECKING:
    from collections.abc import Callable

TRAININGS: 'dict[str, Callable[[SessionConfig], Driller]]' = {
    'drill': build_drill_instance,
}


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


CLIENTS: 'dict[str, Callable[[SessionConfig, CubeSource], SolveClient]]' = {
    'solve': build_solve_client,
    'daily': build_daily_client,
    'ghost': build_ghost_client,
    'train': build_train_client,
}


class RoutineRunner:
    """The steps of a routine, one after the other."""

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
        # Whether the next steps count on the cube
        self.cubed = False

    async def run(self) -> int:
        """
        Go through the steps.

        The cube is looked for once, by the first step, then handed over
        from one step to the next, and released whatever happens. A step
        left with ``q`` gives way to the next one. A step that cannot be
        run stops the whole routine, having said why.

        A routine is solved on a cube, producing no keyboard nor mouse
        event for as long as it lasts, so it holds a wake lock from end
        to end.

        Returns:
            Exit code (0 for success).

        """
        started_at = time.monotonic_ns()

        try:
            with keep_awake():
                for number, session_config in enumerate(self.sessions, 1):
                    code = await self.run_step(number, session_config)
                    if code:
                        return code

            elapsed_ns = time.monotonic_ns() - started_at
            duration = format_time(elapsed_ns, allow_dnf=False)
            console.print(
                f'[routine]🏆 Routine complete ![/routine] '
                f'[time]{ duration }[/time]',
            )
        except SESSION_ERRORS as error:
            console.print('😱', str(error), style='warning')
            return 1
        finally:
            await self.cube.leave()

        return 0

    async def run_step(
            self, number: int, session_config: SessionConfig,
    ) -> int:
        """
        Run a step.

        Args:
            number: Its rank, from 1.
            session_config: The step.

        Returns:
            Exit code, anything but 0 ending the routine.

        """
        self.check_cube()

        session_type = session_config.get('type', '')
        console.print(
            f'🥋 Routine { number }/{ len(self.sessions) }:'
            f' { session_type.title() }',
            style='routine',
        )

        if session_type in TRAININGS:
            await self.train(
                TRAININGS[session_type](session_config), session_config,
            )
            return 0
        if session_type in CLIENTS:
            return await self.solve(
                CLIENTS[session_type](session_config, self.cube),
            )

        console.print(
            f'😱 Unknown session type: { session_type }', style='warning',
        )

        return 1

    async def solve(self, client: SolveClient) -> int:
        """
        Run a step solved with the daemon.

        Args:
            client: The client of its command.

        Returns:
            Exit code of the step.

        """
        client.options.bluetooth = self.device
        client.options.use_gyroscope = self.use_gyroscope

        code = await client.run()

        if client.waiting:
            # Left in front of a lost cube, not to go on without it
            self.cubed = True
            self.check_cube()
        # Or decided to
        self.cubed = self.cube.connected

        return code

    async def train(
            self,
            instance: Driller,
            session_config: SessionConfig,
    ) -> None:
        """
        Run a training, the cube being lent to it.

        Args:
            instance: What trains.
            session_config: The step.

        """
        if self.device is not None and not self.cube.sought:
            self.cubed = await self.cube.connect(
                self.device, use_gyroscope=self.use_gyroscope,
            )
        if self.cube.connected:
            await self.cube.lend(instance)
        self.check_cube()

        try:
            await run_session(
                instance,
                session_config.get('count', 0),
                show_stats=session_config.get('show_stats', False),
            )
        finally:
            if instance.bluetooth_interface:
                await self.cube.take_back(instance)

    def check_cube(self) -> None:
        """
        End the routine when its cube left between two steps.

        Raises:
            CubeDisconnectedError: It did.

        """
        if self.cubed and not self.cube.connected:
            msg = 'Cube disconnected, ending the session.'
            raise CubeDisconnectedError(msg)
