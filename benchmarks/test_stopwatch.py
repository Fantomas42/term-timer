"""
Benchmarks of the stopwatch display, redrawn thirty times per second.

The frames are rendered in truecolor for a terminal, above the keys and the
status bar of a session, and written to /dev/null so that the terminal
emulator never enters the measure. Run them with:

    pytest benchmarks --no-cov --benchmark-autosave
    pytest benchmarks --no-cov --benchmark-compare
"""
import itertools
from collections.abc import Iterator

import pytest
from cubing_algs.vcube import VCube
from pytest_benchmark.fixture import BenchmarkFixture
from rich.console import Console as RichConsole

from benchmarks.harness import METHOD
from benchmarks.harness import ORIENTATION
from benchmarks.harness import SCRAMBLE
from benchmarks.harness import SOLUTION
from benchmarks.harness import build_screen
from benchmarks.harness import session_terminal
from term_timer.client.screen import SolveScreen
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.engine.events import RecordedMove
from term_timer.engine.steps import StepTracker

ELAPSED = 12_345_000_000

MINUTE = 60_000_000_000

# Steps already there when another one is done
STEPS = 6


@pytest.fixture
def terminal() -> Iterator[RichConsole]:
    """
    Send the terminal output, Rich's and the cursor moves, to /dev/null.

    Yields:
        A console rendering like the application one, in truecolor.

    """
    with session_terminal() as console:
        yield console


def drawn_screen(console: RichConsole) -> SolveScreen:
    """
    Build a screen whose stopwatch line is already drawn.

    Returns:
        The screen, one frame displayed.

    """
    screen = build_screen(console)
    screen.print_timer(ELAPSED, 'timer_10')

    return screen


def test_timer_frame(
        benchmark: BenchmarkFixture, terminal: RichConsole,
) -> None:
    """A frame of the running time, the cost paid at every refresh."""
    screen = drawn_screen(terminal)
    clock = itertools.count(ELAPSED, 33_000_000)

    benchmark(lambda: screen.print_timer(next(clock) % MINUTE, 'timer_10'))


def test_step_line(
        benchmark: BenchmarkFixture, terminal: RichConsole,
) -> None:
    """A step done, raced against a ghost: the whole frame drawn again."""
    screen = drawn_screen(terminal)
    screen.init_step_tracking()
    clock = itertools.count(ELAPSED, 33_000_000)

    def show() -> None:
        screen.steps.append({
            'name': 'F2L FR', 'index': 1, 'time': ELAPSED, 'delta': 1,
            'htm': 8, 'ghost': ELAPSED + 1,
        })
        screen.done_steps[STEPS:] = []
        screen.check_and_print_steps(ELAPSED, 'timer_10')
        screen.print_timer(next(clock) % MINUTE, 'timer_10')

    benchmark(show)


def test_step_detection(benchmark: BenchmarkFixture) -> None:
    """The F2L slots checked on a new cube state, cross just solved."""
    tracker = StepTracker(METHOD, ORIENTATION)
    cube = VCube(size=3)
    cube.rotate(SCRAMBLE)
    moves = []

    for move, milliseconds in SOLUTION:
        cube.rotate(move)
        moves.append(RecordedMove(move, milliseconds * MS_TO_NS_FACTOR))
        tracker.follow(cube.state, moves, moves[-1].clock)
        if tracker.group:
            break

    if tracker.group != 1:
        pytest.fail('the cross is never detected')

    benchmark(tracker.follow, cube.state, moves, moves[-1].clock)
