"""
Shared data and builders of the benchmarks.

The recorded solve is ``replay.json``, the very file the session benchmark
replays, so that the micro benchmarks and the session measure the same
attempt. Its scramble and solution are both in the frame of the cube,
held in the DF orientation: the moves are fed as a cube sends them.
"""
import io
import json
import os
from collections.abc import Generator
from contextlib import contextmanager
from contextlib import redirect_stderr
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from typing import override
from unittest.mock import patch

from cubing_algs.parsing import parse_moves
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.transform.translate import translate_moves
from rich.console import Console as RichConsole
from rich.theme import Theme

from term_timer.arguments import get_parser
from term_timer.bluetooth.replay import parse_timed_moves
from term_timer.client.footer import Footer
from term_timer.client.footer import session_keys
from term_timer.client.screen import SolveScreen
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.engine.session import SessionEngine
from term_timer.engine.session import SessionOptions
from term_timer.engine.steps import GhostSplits
from term_timer.interface.console import theme
from term_timer.interface.design.screen import SCREEN
from term_timer.solve import Solve

REPLAY_PATH = Path(__file__).with_name('replay.json')

REPLAY: dict[str, Any] = json.loads(REPLAY_PATH.read_text(encoding='utf-8'))

SCRAMBLE: str = REPLAY['solves'][0]['scramble']

# Recorded with this orientation and analysed with this method
ORIENTATION = 'DF'
METHOD = 'cf4op'

# The client holding the cube
CLIENT = 'bench'

# (move, milliseconds since the first move) of the recorded solution
SOLUTION: list[tuple[str, int]] = parse_timed_moves(
    REPLAY['solves'][0]['solution'],
)

SOLUTION_TIME: int = (SOLUTION[-1][1] + 1) * MS_TO_NS_FACTOR


class NullTerminal(io.TextIOWrapper):
    """A terminal nobody looks at, its emulator being out of the measure."""

    @override
    def isatty(self) -> bool:
        """
        Claim to be a terminal.

        Returns:
            True.

        """
        return True


@contextmanager
def session_terminal() -> Generator[RichConsole]:
    """
    Open a session in a terminal going nowhere, its keys and bar pinned.

    Yields:
        A console rendering like the application one, in truecolor.

    """
    options = get_parser().parse_args(['solve'])
    footer = Footer('solve', options)
    footer.offer(session_keys({'attempt.stop': []}), cubed=True)

    with (
        NullTerminal(Path(os.devnull).open('wb'), encoding='utf-8') as null,
        redirect_stdout(null), redirect_stderr(null),
        patch.object(SCREEN, 'console', RichConsole(
            force_terminal=True, color_system='truecolor', highlighter=None,
        )),
        SCREEN.session(footer.draw),
    ):
        yield RichConsole(
            force_terminal=True,
            color_system='truecolor',
            highlighter=None,
            theme=Theme(theme),
            width=120,
        )


def build_screen(console: RichConsole) -> SolveScreen:
    """
    Build the screen of a session, showing all it can but the graphs.

    Args:
        console: Where it is drawn.

    Returns:
        The screen, the recorded solve being its next one.

    """
    options = get_parser().parse_args(
        ['solve', '-m', METHOD, '-o', ORIENTATION],
    )
    options.show_highlights = True
    options.show_doctor = True
    options.show_reconstruction = True
    options.show_steps = True
    options.show_time_graph = False
    options.show_tps_graph = False
    options.show_fluency_graph = False
    options.show_recognition_graph = False
    options.show_cube = False

    screen = SolveScreen(options)
    screen.console = console
    screen.scramble = parse_moves(SCRAMBLE)
    screen.scramble_oriented = translate_moves(
        screen.cube_orientation_moves,
    )(screen.scramble)

    return screen


def build_engine(
        *, show_steps: bool = False, splits: GhostSplits = (),
) -> SessionEngine:
    """
    Build the engine of a session, a solved cube waiting for its scramble.

    Args:
        show_steps: Whether the steps are watched.
        splits: Times of the ghost to beat.

    Returns:
        The engine.

    """
    engine = SessionEngine(SessionOptions(
        method=METHOD, orientation=ORIENTATION, show_steps=show_steps,
    ))
    engine.open()
    engine.prepare(parse_moves(SCRAMBLE), splits)
    engine.attach(CLIENT, SOLVED_FACELETS_3x3x3)

    return engine


def build_solve(time: int, solve_id: int) -> Solve:
    """
    Build the recorded solve, as saved at the end of the attempt.

    Returns:
        A fresh solve, none of its analyses computed yet.

    """
    solve = Solve(
        1_700_000_000 + solve_id * 60,
        time,
        SCRAMBLE,
        timer='Term-Timer',
        device=REPLAY['device']['name'],
        session='benchmark',
        solve_id=solve_id,
        cube_size=3,
        moves=' '.join(f'{ move }@{ ms }' for move, ms in SOLUTION),
    )
    solve.method_name = METHOD
    solve.orientation = ORIENTATION

    return solve
