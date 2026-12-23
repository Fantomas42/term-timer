"""Interface modules providing mixins for timer and trainer functionality."""
import logging
import time
from datetime import datetime
from datetime import timezone

from cubing_algs.algorithm import Algorithm

from term_timer.constants import ESCAPE_CHAR
from term_timer.constants import HELP_CHAR as HELP_CHAR
from term_timer.interface.bluetooth import Bluetooth
from term_timer.interface.commands import CommandPrompt
from term_timer.interface.console import Console
from term_timer.interface.controler import Controler
from term_timer.interface.cube import Orienter
from term_timer.interface.gesture import Gesture
from term_timer.interface.getcher import Getcher
from term_timer.interface.inspection import Inspecter
from term_timer.interface.scrambler import Scrambler
from term_timer.interface.series import SeriesReporter
from term_timer.interface.sounds import SOUND_PLAYER
from term_timer.interface.state import State
from term_timer.interface.stopwatch import StopWatch
from term_timer.interface.terminal import Terminal
from term_timer.logger import spawn

logger = logging.getLogger(__name__)


class SolveInterface(
        State,
        Terminal,
        Console,
        Controler,
        Getcher,
        Orienter,
        StopWatch,
        Inspecter,
        Scrambler,
        SeriesReporter,
        Gesture,
        CommandPrompt,
        Bluetooth,
):
    """
    Main interface combining all mixins for solve timing and tracking.

    This class uses multiple inheritance with mixins to provide a complete
    solving interface. Each mixin provides specific functionality:
    - State: State management and transitions
    - Terminal: Low-level terminal control
    - Console: Rich console output
    - Controler: Async task coordination
    - Getcher: Async keyboard input
    - Orienter: Cube orientation handling
    - StopWatch: Timer functionality
    - Inspecter: Inspection countdown
    - Scrambler: Scramble tracking
    - SeriesReporter: Rolling-average series display
    - Gesture: Gesture detection
    - Bluetooth: Bluetooth cube integration

    Attributes:
        date: Timestamp of the current solve in UTC seconds since epoch.
        session: Name of the current solving session.
        cube_size: Size of the cube being solved (2-7).

    """

    def __init__(self) -> None:
        """Initialize the solve interface with default state values."""
        super().__init__()

        self.date: float = 0.0
        self.session: str = ''
        self.cube_size: int = 3

    def init_solve(self) -> None:
        """
        Reset all state variables to prepare for a new solve attempt.

        Clears timing data, scramble information, moves history, and all
        synchronization events. Sets the solve state to 'init' and records
        the current timestamp.
        """
        self.set_state('init')
        self.date = datetime.now(tz=timezone.utc).timestamp()  # noqa: UP017
        self.end_time = 0
        self.start_time = 0
        self.elapsed_time = 0

        self.moves = []

        self.save_moves = Algorithm()
        self.save_gesture = ''
        self.save_gesture_event.clear()

        self.scramble = Algorithm()
        self.scrambled = Algorithm()
        self.scramble_oriented = Algorithm()
        self.facelets_scrambled = ''
        self.scramble_completed_event.clear()
        self.reset_scramble_frame()

        self.solve_started_event.clear()
        self.solve_completed_event.clear()

        self.inspection_completed_event.clear()

    async def inspect_solve(self) -> bool:
        """
        Execute the inspection countdown phase before solve start.

        Runs the inspection countdown task and waits for either keyboard
        input or bluetooth solve start event. Sets the inspection completed
        event when finished. Handles both bluetooth and non-bluetooth modes.

        Returns:
            True if user quit (pressed 'q' or ESC) in bluetooth mode,
            False otherwise.

        """
        inspection_task = spawn(self.inspection(), 'inspection')

        if self.bluetooth_interface:
            getch_task = spawn(
                self.getch('inspected', self.countdown),
                'getch-inspected',
            )
            tasks = [
                getch_task,
                spawn(
                    self.solve_started_event.wait(),
                    'event-solve-started',
                ),
            ]
            await self.wait_control(tasks)

            if not self.inspection_completed_event.is_set():
                self.inspection_completed_event.set()

            if not self.solve_started_event.is_set():
                result = getch_task.result()
                char = result if isinstance(result, str) else ''
                if not char:
                    SOUND_PLAYER.la_4()
                elif char in {'q', ESCAPE_CHAR}:
                    await inspection_task
                    return True
        else:
            char = await self.getch('inspected', self.countdown)
            if not char:
                SOUND_PLAYER.la_4()
            self.inspection_completed_event.set()
            if char in {'q', ESCAPE_CHAR}:
                await inspection_task
                return True

        await inspection_task
        return False

    def stop_solve(self) -> None:
        """
        Stop the running solve, the way the keyboard stop does.

        Stamps the end time and releases the stopwatch. Used when the
        solve ends on something else than the cube reaching its target
        state: a key press, or a replay closing a DNF attempt.
        """
        self.end_time = time.perf_counter_ns()
        self.solve_completed_event.set()

    async def time_solve(self) -> None:
        """
        Record solve duration with live stopwatch display.

        Captures the start time if not already set, displays a running
        stopwatch, and waits for solve completion via keyboard or bluetooth
        cube. Records the end time and logs the stop event source.
        """
        if not self.start_time:
            self.start_time = time.perf_counter_ns()

        stopwatch_task = spawn(self.stopwatch(), 'stopwatch')

        if self.bluetooth_interface:
            tasks = [
                spawn(self.getch('stop'), 'getch-stop'),
                spawn(
                    self.solve_completed_event.wait(),
                    'event-solve-completed',
                ),
            ]
            await self.wait_control(tasks)

            if not self.solve_completed_event.is_set():
                self.stop_solve()
                logger.info('Keyboard Stop: %s', self.end_time)
        else:
            await self.getch('stop')

            self.stop_solve()
            logger.info('Keyboard Stop: %s', self.end_time)

        await stopwatch_task
