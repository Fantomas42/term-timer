"""The screen of a solving session: it draws, and decides of nothing."""
import logging
import time
from argparse import Namespace
from collections import deque
from contextlib import AbstractContextManager
from contextlib import ExitStack
from contextlib import contextmanager
from contextlib import nullcontext
from functools import partial
from typing import TYPE_CHECKING
from typing import Any
from typing import Final
from typing import Literal

from cubing_algs.algorithm import Algorithm
from cubing_algs.move import Move
from cubing_algs.parsing import parse_moves
from cubing_algs.vcube import VCube

from term_timer.client.footer import Footer
from term_timer.constants import DNF
from term_timer.formatter import format_time
from term_timer.interface.commands import CommandPrompt
from term_timer.interface.cube import Orienter
from term_timer.interface.design.bricks.message import LIGHTS
from term_timer.interface.design.bricks.message import MessageKind
from term_timer.interface.design.bricks.text import hold
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import current_theme
from term_timer.interface.inspection import Inspecter
from term_timer.interface.report import SolveReporter
from term_timer.interface.scrambler import Scrambler
from term_timer.interface.screens.notice import notice
from term_timer.interface.screens.notice import remark
from term_timer.interface.screens.result import draw_result
from term_timer.interface.screens.result import plain_result
from term_timer.interface.screens.result import read_result
from term_timer.interface.screens.running import Step
from term_timer.interface.sounds import SOUND_PLAYER
from term_timer.interface.stopwatch import StopWatch
from term_timer.logger import spawn
from term_timer.methods import get_method_analyser
from term_timer.orientation import find_hold_correction
from term_timer.solve import Solve

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Callable
    from collections.abc import Generator
    from collections.abc import Iterable

    from term_timer.bluetooth.interface import BluetoothInterface
    from term_timer.interface.design.bricks.text import Content
    from term_timer.interface.design.theme import TerminalTheme
    from term_timer.interface.screens.result import Figures

logger = logging.getLogger(__name__)

# Columns wiped by a full clear, whatever was written there
LINE_WIDTH: Final = 100

# Commands of the prompt, by the verdict the daemon takes. The ones
# ending the session go with the verdict they add an end to.
PROMPTED: Final = (
    ('dnf', ('dnf',)),
    ('plus_two', ('plus_two',)),
    ('retry', ('retry',)),
    ('discard', ('discard', 'quit')),
    ('save', ('save_quit', 'save')),
)


class SolveScreen(  # ruff: ignore[too-many-public-methods]
        Orienter,
        StopWatch,
        Inspecter,
        Scrambler,
        CommandPrompt,
        SolveReporter,
):
    """
    What a solver sees and hears of a session.

    The states come from the daemon: the displays running by themselves,
    the inspection and the stopwatch, are started and stopped from here.
    """

    def __init__(
            self, options: Namespace, footer: Footer | None = None,
    ) -> None:
        """
        Prepare the screen.

        Args:
            options: The command line, for what it shows.
            footer: The keys and the status bar to pin at the bottom, None
                for a screen showing them its own way.

        """
        super().__init__()

        self.footer = footer

        self.free_play = options.free_play
        self.show_cube = options.show_cube
        self.show_reconstruction = options.show_reconstruction
        self.show_highlights = options.show_highlights
        self.show_doctor = options.show_doctor
        self.show_time_graph = options.show_time_graph
        self.show_tps_graph = options.show_tps_graph
        self.show_fluency_graph = options.show_fluency_graph
        self.show_recognition_graph = options.show_recognition_graph
        self.show_steps = options.show_steps
        self.method = options.method
        self.orientation_faces = options.orientation
        self.metronome = options.metronome
        self.countdown = options.countdown
        self.inspection_length = options.countdown

        # Set for the attempts made on a cube, for the prompts to name
        # the gestures
        self.bluetooth_interface: BluetoothInterface | None = None
        # Steps done, waiting for the next frame
        self.steps: deque[dict[str, Any]] = deque()
        self.applied = ''
        self.display: asyncio.Task[None] | None = None
        self.cursor = ExitStack()
        self.cursor_hidden = False

    def pinned(self) -> AbstractContextManager[None]:
        """
        Pin the keys and the status bar at the bottom of the terminal.

        Returns:
            What gives the terminal back.

        """
        if self.footer is None:
            return nullcontext()

        return SCREEN.session(self.footer.draw, self.footer.draw_question)

    def spell_keys(self) -> None:
        """Write the keys of a question where they cannot be pinned."""
        if self.footer and SCREEN.drawing and not SCREEN.pinned:
            SCREEN.show(
                self.footer.draw_question(current_theme(), SCREEN.width),
            )

    # What runs by itself

    @staticmethod
    @contextmanager
    def hidden_cursor() -> 'Generator[None]':
        """
        Hide the cursor for as long as something is redrawn in place.

        Yields:
            None, the cursor being there again whatever happens.

        """
        SCREEN.cursor(visible=False)
        try:
            yield
        finally:
            SCREEN.cursor(visible=True)

    @staticmethod
    def clear_line(*, full: bool) -> None:
        """
        Clear what is redrawn in place.

        During a session it is the living block. Elsewhere it is the line
        the cursor is on, if there is a terminal.

        Args:
            full: Whether to blank it, and not only to go back to its start.

        """
        if SCREEN.region or not SCREEN.drawing:
            SCREEN.live(None)
        else:
            SCREEN.restart_line(blank=LINE_WIDTH if full else 0)

    def hide_cursor(self) -> None:
        """Hide the cursor until the display changes."""
        if not self.cursor_hidden:
            self.cursor_hidden = True
            self.cursor.enter_context(self.hidden_cursor())

    async def still(self) -> None:
        """
        Stop what runs by itself, and wait for its last words.

        A scramble nobody applies any more joins the history.
        """
        self.close_scramble()
        self.cursor_hidden = False
        self.cursor.close()

        display, self.display = self.display, None
        if display is not None:
            self.inspection_completed_event.set()
            self.solve_completed_event.set()
            await display

    async def wipe(self) -> None:
        """Stop what runs by itself, and clear the current line."""
        await self.still()
        self.clear_line(full=True)

    def start_inspection(self, seconds: float) -> None:
        """
        Run the countdown.

        Args:
            seconds: What is left of it.

        """
        self.countdown = seconds  # type: ignore[assignment]
        self.inspection_completed_event.clear()
        self.display = spawn(self.inspection(), 'inspection')

    def start_stopwatch(self, clock: int) -> None:
        """
        Run the stopwatch.

        Args:
            clock: Date of the start.

        """
        self.steps.clear()
        self.start_time = self.end_time = clock
        self.solve_completed_event.clear()
        self.display = spawn(self.stopwatch(), 'stopwatch')

    async def stop_stopwatch(self, clock: int) -> None:
        """
        Stop the stopwatch, its last steps being printed.

        Args:
            clock: Date of the stop.

        """
        self.end_time = clock
        await self.still()

    def init_step_tracking(self) -> None:
        """Give the steps the width of the longest one."""
        self.step_width = 0

        if self.show_steps:
            analyser = get_method_analyser(self.method)
            self.step_width = max(
                (
                    len(label or name)
                    for group in analyser.step_groups
                    for name, label in group
                ),
                default=max(map(len, analyser.step_list), default=0),
            )

    def check_and_print_steps(
            self,
            elapsed_time: int,  # ruff: ignore[unused-method-parameter]
            style: str,  # ruff: ignore[unused-method-parameter]
            *,
            final: bool = False,
    ) -> None:
        """
        Note the steps the daemon saw done since the last frame.

        Args:
            elapsed_time: Time of the frame.
            style: Style of that time.
            final: Whether the time is stopped.

        """
        while self.steps:
            step = self.steps.popleft()
            self.add_step(
                Step(
                    step['name'], step['time'], step['delta'], step['htm'],
                    step['ghost'],
                ),
                # Several steps may be left: one verdict is enough
                last=final and not (step['ghost'] and self.steps),
            )

    # The scramble

    def scramble_line(self, data: dict[str, Any]) -> None:
        """
        Show a scramble.

        Args:
            data: The scramble, as told by the daemon.

        """
        self.scramble = parse_moves(data['scramble'])
        self.scramble_oriented = parse_moves(data['oriented'])
        self.counter = data['index']
        self.applied = ''
        self.misoriented_signaled = False

        self.start_line(
            VCube(data['facelets'], size=data['cube_size'], check=False),
        )

        if self.bluetooth_interface is not None:
            # The line is drawn again at every move
            self.hide_cursor()

    def progress_line(self, data: dict[str, Any]) -> None:
        """
        Show the scramble being applied.

        Args:
            data: The progress, as told by the daemon.

        """
        status = data['status']
        complete = status == 'complete'
        correcting = len(data['applied']) < len(self.applied)
        self.applied = data['applied']

        if complete:
            SOUND_PLAYER.solve_scrambled()

        if status == 'on_track':
            self.misoriented_signaled = False
        elif status == 'wrong_face' and not correcting:
            SOUND_PLAYER.cube_move_missed()
        elif status == 'wrong_direction' and not self.misoriented_signaled:
            self.misoriented_signaled = True
            SOUND_PLAYER.cube_move_misoriented()

        applied = parse_moves(self.applied)
        if self.applying:
            done = data['done']
            # Kept once the mistake is undone, for the cube to be turned
            if not len(applied) == done <= self.applying.done:
                self.applying = self.applying._replace(
                    correction=find_hold_correction(
                        applied, self.scramble_oriented,
                    ),
                )
            # Told once it is over, unless by a daemon started before that
            time = data.get('time', 0)
            self.applying = self.applying._replace(
                done=done, time=time,
                tps=Solve.compute_tps(data.get('qtm', 0), time),
            )
        self.print_scramble_frame(
            self.color_applied(applied), is_complete=complete,
        )

    def color_applied(self, applied: Algorithm) -> str:
        """
        Color the moves applied, from what the scramble expects.

        The right face turned the wrong way has its sign too, after it to
        keep it under the one expected. Half of a double move is no mistake.

        Args:
            applied: The moves, in the frame of the solver.

        Returns:
            The moves, with the tags of the theme.

        """
        parts = []
        tone: Literal['', 'caution', 'bad'] = ''
        for index, move in enumerate(applied):
            expected = (
                self.scramble_oriented[index]
                if index < len(self.scramble_oriented) else Move('.')
            )
            last = index + 1 == len(applied)
            style = 'bold text' if last else 'text'
            sign = ''
            if tone or move != expected:
                tone = (
                    'caution' if not tone and expected[0] == move[0]
                    else 'bad'
                )
                style = f'bold { tone }'
                if tone == 'caution' and not (last and expected.is_double):
                    sign = hold(f' { LIGHTS[tone][0].strip() }')
            parts.append(f'[{ style }]{ move }{ sign }[/{ style }]')

        return ' '.join(parts)

    # The result

    def result_line(
            self,
            solve: 'Solve',
            stats: dict[str, Any],
            records: list[dict[str, Any]],
    ) -> None:
        """
        Show what an attempt is worth.

        Args:
            solve: The attempt.
            stats: The averages, this attempt included.
            records: The records it broke.

        """
        if solve.flag == DNF:
            SOUND_PLAYER.solve_failed()
        else:
            SOUND_PLAYER.solve_success()

        figures = self.show_analysis(solve) if solve.advanced else None
        result = read_result(
            self.attempt, solve, stats, records, figures,
        )._replace(target=self.target)
        SCREEN.present(
            partial(draw_result, result), partial(plain_result, result),
        )

    def show_analysis(self, solve: 'Solve') -> 'Figures | None':
        """
        Show the analysis, a failure of it costing nothing else.

        Args:
            solve: The attempt.

        Returns:
            What its moves tell, None when they tell nothing.

        """
        started = time.monotonic()
        figures = None
        try:
            figures = self.analysis_line(solve)
        except Exception:
            # The time is saved, and its decision is waited for: this is
            # no reason to leave
            logger.exception('The solve %s cannot be analysed', solve.date)
            self.say('This solve cannot be analysed, see the log.', 'caution')
        logger.debug('Analysed in %.3fs', time.monotonic() - started)

        return figures

    def settle_line(self, verdicts: list[str]) -> None:
        """
        Note what can be done of the attempt, for the help naming it.

        Args:
            verdicts: What the daemon takes for an answer.

        """
        self.commands_line(
            ' Saving ',
            'Press any key to save and continue',
            [
                command for verdict, commands in PROMPTED
                if verdict in verdicts
                for command in commands
            ],
        )

    def help_lines(self) -> None:
        """Unfold the commands of the prompt, and ask again."""
        title, lead, tokens = self.save_commands
        self.commands_help(tokens)
        self.commands_line(title, lead, tokens)

    def say(
            self,
            sentence: str,
            kind: MessageKind | None = None,
            command: str = '',
    ) -> None:
        """
        Say something about the session.

        Args:
            sentence: What happens.
            kind: What its light tells, None for the sentence alone.
            command: The command helping with it.

        """
        if kind is None:
            self.write_lines(lambda *_: [sentence], lambda: [sentence])
        else:
            self.write_lines(*notice(kind, sentence, command))

    @staticmethod
    def write_lines(
            draw: 'Callable[[TerminalTheme, int], Iterable[Content]]',
            plain: 'Callable[[], Iterable[Content]]',
    ) -> None:
        """
        Write among the lines of the session.

        A client drawing its own way has only this to redefine.

        Args:
            draw: The screen, for a theme and a width.
            plain: The same data as plain text.

        """
        SCREEN.present(draw, plain)

    def verdict_line(
            self, message: str, style: MessageKind = 'caution',
    ) -> None:
        """
        Say what became of the attempt.

        Args:
            message: What was decided, after the name of the attempt, with
                the tags of the theme.
            style: What its light tells.

        """
        self.write_lines(*remark(style, f'{ self.attempt } { message }'))

    def duration_line(self, elapsed: int) -> None:
        """
        Say how long the session lasted.

        Args:
            elapsed: Nanoseconds.

        """
        spent = format_time(elapsed, allow_dnf=False)
        self.write_lines(*remark(
            'none',
            f'[dim]Session duration[/dim] [bold text]{ spent }[/bold text]',
        ))
