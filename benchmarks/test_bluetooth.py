"""
Benchmarks of the moves received from a Bluetooth cube.

Each benchmark feeds the moves of the recorded solve to the engine that
decides of them, the way there being measured by the benchmark of the
daemon. Run them with:

    pytest benchmarks --no-cov --benchmark-autosave
    pytest benchmarks --no-cov --benchmark-compare
"""
import math
from functools import partial
from typing import Any
from unittest.mock import MagicMock

import pytest
from cubing_algs.vcube import VCube
from pytest_benchmark.fixture import BenchmarkFixture

from benchmarks.harness import METHOD
from benchmarks.harness import SCRAMBLE
from benchmarks.harness import SOLUTION
from benchmarks.harness import SOLUTION_TIME
from benchmarks.harness import build_engine
from benchmarks.harness import build_screen
from benchmarks.harness import build_solve
from benchmarks.harness import session_terminal
from term_timer.bluetooth.annotations import QuaternionDict
from term_timer.bluetooth.gyroscope import HoldTracker
from term_timer.constants import MS_TO_NS_FACTOR
from term_timer.engine.events import PROGRESS_TOPIC
from term_timer.engine.events import Event
from term_timer.engine.events import State
from term_timer.engine.session import SessionEngine
from term_timer.engine.steps import tracked_groups

ROUNDS = 50

GYRO_EVENTS = 1_000
# A GAN12 gives its orientation every 40 ms
GYRO_PERIOD = 40 * MS_TO_NS_FACTOR

# A move of the scramble every 300ms
SCRAMBLE_MOVES = [
    (move, index * 300) for index, move in enumerate(SCRAMBLE.split())
]

# Fractional steps of an additive recurrence, irrational and independent
SEQUENCE_STEPS = (math.sqrt(2), math.sqrt(3), math.sqrt(5))


def feed(
        engine: SessionEngine, moves: list[tuple[str, int]],
) -> list[Event]:
    """
    Hand moves to the engine, as the daemon does.

    Returns:
        What it makes of them.

    """
    events = []
    for move, milliseconds in moves:
        events += engine.move(move, milliseconds * MS_TO_NS_FACTOR)

    return events


def scrambling_engine(
        **options: Any,  # ruff: ignore[any-type]
) -> tuple[tuple[SessionEngine], dict[str, object]]:
    """
    Build an engine whose solved cube waits for the scramble moves.

    Returns:
        The arguments of one round.

    """
    return (build_engine(**options),), {}


def solving_engine(
        **options: Any,  # ruff: ignore[any-type]
) -> tuple[tuple[SessionEngine], dict[str, object]]:
    """
    Build an engine whose cube is scrambled.

    Returns:
        The arguments of one round.

    """
    engine = build_engine(**options)
    feed(engine, SCRAMBLE_MOVES)

    return (engine,), {}


def solve(engine: SessionEngine) -> None:
    """Solve the cube of an engine."""
    feed(engine, SOLUTION)
    if engine.demand is None:
        pytest.fail('the recorded solution never solves the cube')


def test_solving_moves(benchmark: BenchmarkFixture) -> None:
    """The 70 moves of the solve, until the cube is solved."""
    benchmark.pedantic(solve, setup=solving_engine, rounds=ROUNDS)


def test_raced_moves(benchmark: BenchmarkFixture) -> None:
    """The same moves, their steps being raced against a ghost."""
    splits = build_solve(SOLUTION_TIME, 1).ghost_splits(
        tracked_groups(METHOD),
    )
    benchmark.pedantic(
        solve, setup=partial(solving_engine, show_steps=True, splits=splits),
        rounds=ROUNDS,
    )


def test_scramble_moves(benchmark: BenchmarkFixture) -> None:
    """The 20 moves of the scramble, its progress redrawn at every move."""
    with session_terminal():
        screen = build_screen()
        screen.show_cube = True
        screen.bluetooth_interface = MagicMock()
        scrambled = VCube()
        scrambled.rotate(SCRAMBLE)

        def scramble(engine: SessionEngine) -> None:
            screen.applied = ''
            screen.start_line(scrambled)
            for event in feed(engine, SCRAMBLE_MOVES):
                if event.topic == PROGRESS_TOPIC:
                    screen.progress_line(event.data)
            if engine.state is not State.SCRAMBLED:
                pytest.fail('the scramble is never completed')

        benchmark.pedantic(
            scramble, setup=scrambling_engine, rounds=ROUNDS,
        )


def spread_quaternion(index: int) -> QuaternionDict:
    """
    Give the index-th of unit quaternions spread over all orientations.

    The uniform sampling of a random quaternion, fed with a fixed low
    discrepancy sequence instead of random draws, so that every run
    replays the same samples.

    Returns:
        The quaternion, as decoded from a gyroscope message.

    """
    u1, u2, u3 = (
        math.modf(index * step)[0] for step in SEQUENCE_STEPS
    )
    return {
        'w': math.sqrt(1 - u1) * math.sin(2 * math.pi * u2),
        'x': math.sqrt(1 - u1) * math.cos(2 * math.pi * u2),
        'y': math.sqrt(u1) * math.sin(2 * math.pi * u3),
        'z': math.sqrt(u1) * math.cos(2 * math.pi * u3),
    }


def test_gyroscope_events(benchmark: BenchmarkFixture) -> None:
    """A thousand orientation samples, 40s of a GAN12 with -g."""
    samples = [spread_quaternion(index) for index in range(GYRO_EVENTS)]

    def detect() -> None:
        tracker = HoldTracker()
        for index, sample in enumerate(samples):
            tracker.take(sample, index * GYRO_PERIOD)

    benchmark(detect)
