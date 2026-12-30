"""
Tests for the Bluetooth replay interfaces.

Covers the file loaders/validators, the move-timing helpers, the schedule
event sequence, a full Timer.start() run driven end to end by a
ReplayInterface, and the trainer flavour deriving its moves from the
case trained (no hardware anywhere).
"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from argparse import Namespace
from copy import deepcopy
from pathlib import Path
from random import Random
from typing import Any
from typing import cast
from unittest.mock import AsyncMock
from unittest.mock import Mock
from unittest.mock import patch

from cubing_algs.algorithm import Algorithm
from cubing_algs.parsing import parse_moves
from cubing_algs.transform.translate import translate_moves

from term_timer.bluetooth.annotations import EventDict
from term_timer.bluetooth.replay import HUMAN_SCRAMBLE_PACE_MS
from term_timer.bluetooth.replay import BaseReplayInterface
from term_timer.bluetooth.replay import ReplayFileDict
from term_timer.bluetooth.replay import ReplayInterface
from term_timer.bluetooth.replay import TrainerReplayDict
from term_timer.bluetooth.replay import TrainerReplayFileDict
from term_timer.bluetooth.replay import TrainerReplayInterface
from term_timer.bluetooth.replay import load_replay
from term_timer.bluetooth.replay import load_scramble_replay
from term_timer.bluetooth.replay import load_trainer_replay
from term_timer.bluetooth.replay import paced_moves
from term_timer.bluetooth.replay import parse_timed_moves
from term_timer.bluetooth.replay import scramble_moves_reach_state
from term_timer.bluetooth.replay import validate_replay
from term_timer.bluetooth.replay import validate_trainer_replay
from term_timer.client.train import ReplayedCube
from term_timer.daemon.cases import open_pool
from term_timer.daemon.options import TrainingOptions
from term_timer.engine.session import SessionOptions
from term_timer.engine.training import TrainingEngine
from term_timer.exceptions import ReplayError
from term_timer.fsrs.storage import Trainings
from term_timer.scrambler import trainer as trainer_scramble
from term_timer.tests.doubles import wait_until

EventQueue = asyncio.Queue[list[EventDict] | None]

# CI runners on Windows are consistently slower to schedule asyncio
# tasks than Linux/macOS ones; a bound tight enough to catch a real
# hang on Unix leaves no margin there and times out on healthy runs
TASK_TIMEOUT = 15.0 if sys.platform == 'win32' else 5.0

VALID_REPLAY: dict[str, Any] = {
    'device': {
        'name': 'GAN12 ui Replay',
        'hardware_version': '1.0',
        'software_version': '1.0',
        'battery': 87,
    },
    'solves': [
        {
            'scramble': "R U R' U'",
            'scramble_moves': "R@0 U@10 R'@20 U'@30",
            'inspection': 0.0,
            'start_delay': 0.0,
            'solution': "U@0 R@10 U'@20 R'@30",
        },
    ],
}


def write_replay(data: object) -> str:
    """
    Write a replay payload to a temp file and return its path.

    Args:
        data: The payload to serialize as JSON.

    Returns:
        Path to the written temporary file.

    """
    descriptor, path = tempfile.mkstemp(suffix='.json')
    with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
        json.dump(data, handle)
    return path


class TestReplayLoader(unittest.TestCase):
    """Validation of the replay file loader."""

    def test_load_valid(self) -> None:
        """A well-formed file loads and keeps its solves."""
        path = write_replay(VALID_REPLAY)
        self.addCleanup(Path(path).unlink)

        replay = load_replay(path)

        self.assertEqual(len(replay['solves']), 1)
        self.assertEqual(replay['device']['name'], 'GAN12 ui Replay')

    def test_missing_file(self) -> None:
        """A missing path raises ReplayError."""
        with self.assertRaises(ReplayError):
            load_replay('/nonexistent/replay.json')

    def test_bad_json(self) -> None:
        """A file that is not valid JSON raises ReplayError."""
        path = write_replay(VALID_REPLAY)
        Path(path).write_text('{not json', encoding='utf-8')
        self.addCleanup(Path(path).unlink)

        with self.assertRaises(ReplayError):
            load_replay(path)

    def test_not_an_object(self) -> None:
        """A top-level JSON array is rejected."""
        with self.assertRaises(ReplayError):
            validate_replay([1, 2, 3])

    def test_missing_device(self) -> None:
        """A payload without a device object is rejected."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        del data['device']

        with self.assertRaises(ReplayError):
            validate_replay(data)

    def test_missing_battery(self) -> None:
        """A device without an integer battery is rejected."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        del data['device']['battery']

        with self.assertRaises(ReplayError):
            validate_replay(data)

    def test_empty_solves(self) -> None:
        """An empty solves list is rejected."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        data['solves'] = []

        with self.assertRaises(ReplayError):
            validate_replay(data)

    def test_missing_scramble(self) -> None:
        """A solve without a scramble is rejected."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        del data['solves'][0]['scramble']

        with self.assertRaises(ReplayError):
            validate_replay(data)

    def test_missing_solution(self) -> None:
        """A solve without a solution is rejected."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        del data['solves'][0]['solution']

        with self.assertRaises(ReplayError):
            validate_replay(data)

    def test_inconsistent_scramble_moves(self) -> None:
        """Scramble moves that miss the scrambled state are rejected."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        data['solves'][0]['scramble_moves'] = 'R@0 U@10'

        with self.assertRaises(ReplayError):
            validate_replay(data)

    def test_scramble_moves_optional(self) -> None:
        """A solve without scramble_moves is accepted (synthesized later)."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        del data['solves'][0]['scramble_moves']

        replay = validate_replay(data)

        self.assertNotIn('scramble_moves', replay['solves'][0])

    def test_finish_moves_optional_on_last_solve(self) -> None:
        """The last solve does not need a finish_moves save gesture."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)

        replay = validate_replay(data)

        self.assertNotIn('finish_moves', replay['solves'][0])

    def test_finish_moves_must_be_string(self) -> None:
        """A non-string finish_moves is rejected."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        data['solves'][0]['finish_moves'] = 42

        with self.assertRaises(ReplayError):
            validate_replay(data)

    def test_finish_moves_required_to_chain(self) -> None:
        """Every solve but the last needs finish_moves to chain."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        data['solves'].append(deepcopy(data['solves'][0]))

        with self.assertRaises(ReplayError):
            validate_replay(data)

    def test_multi_solves_chained_by_finish_moves(self) -> None:
        """A multi-solve file is valid when chained by finish_moves."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        data['solves'].append(deepcopy(data['solves'][0]))
        data['solves'][0]['finish_moves'] = "U@0 U'@250"

        replay = validate_replay(data)

        self.assertEqual(len(replay['solves']), 2)


class TestScrambleReplayLoader(unittest.TestCase):
    """Loading a replay for a command whose scramble is imposed."""

    def load(self, scramble: str, imposed: str) -> ReplayFileDict | None:
        """
        Load a replay racing a scramble against an imposed one.

        Returns:
            The validated payload, or None when no path is given.

        """
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        data['solves'][0]['scramble'] = scramble
        del data['solves'][0]['scramble_moves']

        path = write_replay(data)
        self.addCleanup(Path(path).unlink)

        return load_scramble_replay(path, imposed)

    def test_no_path(self) -> None:
        """Without a path, no replay drives the command."""
        self.assertIsNone(load_scramble_replay('', "R U R' U'"))

    def test_matching_scramble(self) -> None:
        """A replay on the imposed scramble is loaded."""
        replay = self.load("R U R' U'", "R U R' U'")

        self.assertIsNotNone(replay)

    def test_equivalent_scramble(self) -> None:
        """A replay reaching the imposed state otherwise is loaded."""
        replay = self.load("R U R' U' U U U U", "R U R' U'")

        self.assertIsNotNone(replay)

    def test_other_scramble_refused(self) -> None:
        """A replay scrambling elsewhere would hang the timer."""
        with self.assertRaises(ReplayError) as context:
            self.load("R U R'", "R U R' U'")

        self.assertIn('never start', str(context.exception))

    def test_every_solve_checked(self) -> None:
        """A diverging solve is refused wherever it sits in the file."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        data['solves'][0]['finish_moves'] = "U@0 U'@250"
        data['solves'].append(deepcopy(data['solves'][0]))
        data['solves'][1]['scramble'] = "R U R'"
        del data['solves'][1]['scramble_moves']

        path = write_replay(data)
        self.addCleanup(Path(path).unlink)

        with self.assertRaises(ReplayError) as context:
            load_scramble_replay(path, "R U R' U'")

        self.assertIn('#2', str(context.exception))


class TestReplayMoveTiming(unittest.TestCase):
    """Move-timing helpers used to build the replay schedule."""

    def test_parse_timed_moves(self) -> None:
        """Timed moves keep their explicit millisecond offsets."""
        moves = parse_timed_moves("R@0 U'@329 L@989")

        self.assertEqual(moves, [('R', 0), ("U'", 329), ('L', 989)])

    def test_parse_untimed_moves_pace(self) -> None:
        """Untimed moves fall back to the human scramble pace."""
        moves = parse_timed_moves("R U R'")

        self.assertEqual(
            moves,
            [
                ('R', 0),
                ('U', HUMAN_SCRAMBLE_PACE_MS),
                ("R'", 2 * HUMAN_SCRAMBLE_PACE_MS),
            ],
        )

    def test_scramble_moves_reach_state_true(self) -> None:
        """Consistent scramble moves reach the scrambled state."""
        self.assertTrue(
            scramble_moves_reach_state("R@0 U@10 R'@20 U'@30", "R U R' U'"),
        )

    def test_scramble_moves_reach_state_false(self) -> None:
        """Truncated scramble moves do not reach the scrambled state."""
        self.assertFalse(
            scramble_moves_reach_state('R@0 U@10', "R U R' U'"),
        )


class StateStub:
    """Minimal timer state surface, driven by hand instead of a real Timer."""

    def __init__(self, *, free_play: bool = False) -> None:
        """Initialize with an empty state."""
        self.state = ''
        self.state_event = asyncio.Event()
        self.free_play = free_play

    def goto(self, state: str) -> None:
        """Move to a new state and wake anyone waiting on it."""
        self.state = state
        self.state_event.set()


class TestReplayScheduleEvents(unittest.IsolatedAsyncioTestCase):
    """The schedule emits the expected event sequence, no timer involved."""

    @staticmethod
    def drain(queue: EventQueue) -> list[str]:
        """
        Collect event names from the queue until the sentinel or empty.

        Args:
            queue: The replay event queue to drain.

        Returns:
            The ordered event names read from the queue.

        """
        names: list[str] = []
        while not queue.empty():
            batch = queue.get_nowait()
            if batch is None:
                break
            names.extend(event['event'] for event in batch)
        return names

    @staticmethod
    async def advance(
            stub: StateStub,
            queue: EventQueue,
            state: str,
            expected_qsize: int,
    ) -> None:
        """
        Move the stub to a state and wait for the resulting events to land.

        The schedule always finishes queuing a phase's events before it
        blocks on the next wait_for_state, so polling the queue size is a
        deterministic way to know the schedule reached that next wait.

        Args:
            stub: The state stub driving the schedule.
            queue: The replay event queue the schedule pushes to.
            state: The state to move the stub to.
            expected_qsize: Queue size reached once the schedule, now
                unblocked, has queued the phase's events and blocked again.

        """
        stub.goto(state)
        await wait_until(lambda: queue.qsize() >= expected_qsize)

    async def test_schedule_event_sequence(self) -> None:
        """Init events precede the scramble and solution move events."""
        replay = validate_replay(deepcopy(VALID_REPLAY))

        stub = StateStub()
        queue: EventQueue = asyncio.Queue()
        interface = ReplayInterface(queue, replay, stub)

        await interface.send_init_commands()

        await self.advance(stub, queue, 'scrambling', 7)
        await self.advance(stub, queue, 'scrambled', 11)

        await asyncio.wait_for(
            cast('asyncio.Task[None]', interface.schedule_task),
            timeout=TASK_TIMEOUT,
        )

        names = self.drain(queue)

        self.assertEqual(names[:3], ['hardware', 'battery', 'facelets'])
        self.assertEqual(names.count('move'), 8)

    async def test_schedule_synthesizes_scramble(self) -> None:
        """Without scramble_moves the scramble is synthesized from scramble."""
        replay = validate_replay(deepcopy(VALID_REPLAY))
        del replay['solves'][0]['scramble_moves']

        stub = StateStub()
        queue: EventQueue = asyncio.Queue()
        interface = ReplayInterface(queue, replay, stub)

        await interface.send_init_commands()

        await self.advance(stub, queue, 'scrambling', 7)
        await self.advance(stub, queue, 'scrambled', 11)

        await asyncio.wait_for(
            cast('asyncio.Task[None]', interface.schedule_task),
            timeout=TASK_TIMEOUT,
        )

        names = self.drain(queue)

        # 4 synthesized scramble moves + 4 solution moves.
        self.assertEqual(names.count('move'), 8)

    async def test_schedule_skips_gestures_in_free_play(self) -> None:
        """Free play saves nothing, so the gesture is skipped, not waited."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        data['solves'].append(deepcopy(data['solves'][0]))
        data['solves'][0]['finish_moves'] = "U@0 U'@10"
        data['solves'][0]['save_delay'] = 0.0
        replay = validate_replay(data)

        stub = StateStub(free_play=True)
        queue: EventQueue = asyncio.Queue()
        interface = ReplayInterface(queue, replay, stub)

        await interface.send_init_commands()

        await self.advance(stub, queue, 'scrambling', 7)
        await self.advance(stub, queue, 'scrambled', 11)
        # The saving state never comes in free play: the second solve is
        # reached without ever passing through it.
        await self.advance(stub, queue, 'scrambling', 15)
        await self.advance(stub, queue, 'scrambled', 19)

        await asyncio.wait_for(
            cast('asyncio.Task[None]', interface.schedule_task),
            timeout=TASK_TIMEOUT,
        )

        names = self.drain(queue)

        # 2 solves of 4 scramble and 4 solution moves, no gesture.
        self.assertEqual(names.count('move'), 16)

    async def test_schedule_plays_all_solves_and_gestures(self) -> None:
        """Every solve is played, with its finish_moves save gesture."""
        data: dict[str, Any] = deepcopy(VALID_REPLAY)
        data['solves'].append(deepcopy(data['solves'][0]))
        data['solves'][0]['finish_moves'] = "U@0 U'@10"
        data['solves'][0]['save_delay'] = 0.0
        replay = validate_replay(data)

        stub = StateStub()
        queue: EventQueue = asyncio.Queue()
        interface = ReplayInterface(queue, replay, stub)

        await interface.send_init_commands()

        await self.advance(stub, queue, 'scrambling', 7)
        await self.advance(stub, queue, 'scrambled', 11)
        await self.advance(stub, queue, 'saving', 13)
        await self.advance(stub, queue, 'scrambling', 17)
        await self.advance(stub, queue, 'scrambled', 21)

        await asyncio.wait_for(
            cast('asyncio.Task[None]', interface.schedule_task),
            timeout=TASK_TIMEOUT,
        )

        names = self.drain(queue)

        # 2 solves x (4 scramble + 4 solution moves) + 2 gesture moves.
        self.assertEqual(names.count('move'), 18)


VALID_TRAINER_REPLAY: dict[str, Any] = {
    'device': {
        'name': 'GAN12 ui Replay',
        'hardware_version': '1.0',
        'software_version': '1.0',
        'battery': 87,
    },
    'trainings': [
        {
            'start_delay': 0.0,
            'scramble_pace': 0,
            'recognition': 0.0,
            'solve_pace': 0,
        },
    ],
}


class TestTrainerReplayLoader(unittest.TestCase):
    """Validation of the trainer replay file loader."""

    def test_load_valid(self) -> None:
        """A well-formed file loads and keeps its trainings."""
        path = write_replay(VALID_TRAINER_REPLAY)
        self.addCleanup(Path(path).unlink)

        replay = load_trainer_replay(path)

        self.assertIsNotNone(replay)
        loaded = cast('TrainerReplayFileDict', replay)
        self.assertEqual(len(loaded['trainings']), 1)
        self.assertEqual(loaded['device']['name'], 'GAN12 ui Replay')

    def test_no_path_loads_nothing(self) -> None:
        """A command running without --replay gets None."""
        self.assertIsNone(load_trainer_replay(''))
        self.assertIsNone(load_trainer_replay(None))

    def test_missing_file(self) -> None:
        """A missing path raises ReplayError."""
        with self.assertRaises(ReplayError):
            load_trainer_replay('/nonexistent/replay.json')

    def test_empty_training_is_valid(self) -> None:
        """An attempt with no field at all describes a default one."""
        data = deepcopy(VALID_TRAINER_REPLAY)
        data['trainings'] = [{}]

        self.assertEqual(len(validate_trainer_replay(data)['trainings']), 1)

    def test_missing_device(self) -> None:
        """A file without a device is rejected."""
        data = deepcopy(VALID_TRAINER_REPLAY)
        del data['device']

        with self.assertRaises(ReplayError):
            validate_trainer_replay(data)

    def test_empty_trainings(self) -> None:
        """A file without any attempt is rejected."""
        data = deepcopy(VALID_TRAINER_REPLAY)
        data['trainings'] = []

        with self.assertRaises(ReplayError):
            validate_trainer_replay(data)

    def test_unknown_outcome(self) -> None:
        """An outcome the schedule cannot honour is rejected."""
        data = deepcopy(VALID_TRAINER_REPLAY)
        data['trainings'][0]['outcome'] = 'plus_two'

        with self.assertRaises(ReplayError):
            validate_trainer_replay(data)

    def test_malformed_pauses(self) -> None:
        """Pauses that are not [index, seconds] pairs are rejected."""
        data = deepcopy(VALID_TRAINER_REPLAY)
        data['trainings'][0]['pauses'] = [[3]]

        with self.assertRaises(ReplayError):
            validate_trainer_replay(data)

    def test_chained_training_needs_finish_moves(self) -> None:
        """Every attempt but the last needs its save gesture."""
        data = deepcopy(VALID_TRAINER_REPLAY)
        data['trainings'] = [{}, {}]

        with self.assertRaises(ReplayError):
            validate_trainer_replay(data)

    def test_looping_last_training_needs_finish_moves(self) -> None:
        """Looping chains the last attempt back to the first one."""
        data = deepcopy(VALID_TRAINER_REPLAY)
        data['loop'] = True

        with self.assertRaises(ReplayError):
            validate_trainer_replay(data)

    def test_solve_payload_rejected(self) -> None:
        """A solving replay file passed to the trainer is named as such."""
        with self.assertRaises(ReplayError) as context:
            validate_trainer_replay(deepcopy(VALID_REPLAY))

        self.assertIn('"solves"', str(context.exception))

    def test_trainer_payload_rejected_by_solve(self) -> None:
        """A trainer replay file passed to a solving command is refused."""
        with self.assertRaises(ReplayError) as context:
            validate_replay(deepcopy(VALID_TRAINER_REPLAY))

        self.assertIn('"trainings"', str(context.exception))


class TestPacedMoves(unittest.TestCase):
    """Spreading a derived algorithm over a pace."""

    def test_regular_pace(self) -> None:
        """Moves are spaced by the pace, the first one at zero."""
        self.assertEqual(
            paced_moves(parse_moves("R U R'"), 120),
            [('R', 0), ('U', 120), ("R'", 240)],
        )

    def test_pause_delays_the_rest(self) -> None:
        """A pause is added before its move and shifts the following ones."""
        self.assertEqual(
            paced_moves(parse_moves("R U R'"), 100, [[1, 0.5]]),
            [('R', 0), ('U', 600), ("R'", 700)],
        )

    def test_pause_on_first_move(self) -> None:
        """A pause on the first move delays the whole execution."""
        self.assertEqual(
            paced_moves(parse_moves('R U'), 100, [[0, 0.25]]),
            [('R', 250), ('U', 350)],
        )

    def test_no_moves(self) -> None:
        """An empty algorithm produces no event."""
        self.assertEqual(paced_moves(Algorithm(), 100), [])


class TestTrainerReplayDerivation(unittest.TestCase):
    """The moves are derived from the trainer, in the cube frame."""

    @staticmethod
    def build_interface(cube: ReplayedCube) -> TrainerReplayInterface:
        """
        Wire a TrainerReplayInterface onto a cube, schedule idle.

        Args:
            cube: The cube the moves are derived from.

        Returns:
            The interface, ready to be questioned.

        """
        replay = validate_trainer_replay(deepcopy(VALID_TRAINER_REPLAY))
        queue: EventQueue = asyncio.Queue()
        return TrainerReplayInterface(queue, replay, cube)

    @staticmethod
    def build_cube(step: str, orientation: str) -> ReplayedCube:
        """
        Prepare a cube nothing was told of yet.

        Args:
            step: The training step.
            orientation: The orientation of the session.

        Returns:
            The cube.

        """
        return ReplayedCube(
            Namespace(step=step, orientation=orientation), lambda: None,
        )

    @classmethod
    def build_attempt(
            cls,
            step: str,
            code: str,
            *,
            seed: int = 42,
            orientation: str = 'UF',
    ) -> tuple[ReplayedCube, TrainerReplayInterface]:
        """
        Set an attempt up the way the daemon tells it.

        Args:
            step: The training step.
            code: The case to train.
            seed: The RNG seed picking the setup among the best ones.
            orientation: The orientation of the session.

        Returns:
            The cube and the replay interface derived from it.

        """
        pool = open_pool(
            TrainingOptions(step, cases=(code,)),
            Trainings(method='CFOP', step=step, cases={}),
        )
        engine = TrainingEngine(
            SessionOptions(orientation=orientation), step, rated=True,
        )
        engine.open()
        _case, scramble, engine.solution = trainer_scramble(
            step, pool.cases, Random(seed),  # ruff: ignore[suspicious-non-cryptographic-random-usage]
            engine.orientation_moves,
        )
        told = {
            event.topic: event.data for event in engine.prepare(scramble)
        }

        cube = cls.build_cube(step, orientation)
        cube.show(told['session.scramble'])

        return cube, cls.build_interface(cube)

    @classmethod
    def uncompleted(
            cls, step: str, seed: int, *, dnf: bool = False,
    ) -> list[str]:
        """
        List the cases of a step the replay would not resolve as asked.

        Args:
            step: The training step to sweep.
            seed: The RNG seed picking the setup among the best ones.
            dnf: Look for DNF attempts completing the step instead of
                solved attempts failing to.

        Returns:
            The codes of the cases whose execution misses its outcome.

        """
        pool = open_pool(
            TrainingOptions(step),
            Trainings(method='CFOP', step=step, cases={}),
        )
        training: TrainerReplayDict = {'outcome': 'dnf'} if dnf else {}

        missed = []
        for case in pool.cases:
            code = case.case.code
            _trainer, interface = cls.build_attempt(step, code, seed=seed)
            execution = interface.solution_algorithm(training)

            if interface.completes_step(execution) is not dnf:
                continue
            missed.append(code)

        return missed

    def test_scramble_is_the_displayed_setup(self) -> None:
        """The setup played is the one the trainer prints, unoriented."""
        for orientation in ('UF', 'DF', 'RF'):
            with self.subTest(orientation=orientation):
                cube = self.build_cube('oll', orientation)
                cube.scramble_oriented = translate_moves(
                    cube.cube_orientation_moves,
                )(parse_moves("R U R' U'"))
                interface = self.build_interface(cube)

                self.assertEqual(
                    str(interface.scramble_algorithm()),
                    "R U R' U'",
                )

    def test_solution_is_the_reference_one(self) -> None:
        """A solved attempt executes the reference solution of the case."""
        for orientation in ('UF', 'DF', 'RF'):
            with self.subTest(orientation=orientation):
                cube, interface = self.build_attempt(
                    'oll', '01', orientation=orientation,
                )

                # Emitted in the cube frame, so what the solver reads
                # back in the frame of the solver opens on the reference
                # solution, AUFs aside.
                self.assertIn(
                    str(cube.fsrs_reference_solution),
                    str(translate_moves(cube.cube_orientation_moves)(
                        interface.solution_algorithm({}),
                    )),
                )

    def test_solution_completes_the_step(self) -> None:
        """Every case of every step is executed to its completion."""
        for step in ('oll', 'pll', 'f2l'):
            for seed in (7, 42):
                with self.subTest(step=step, seed=seed):
                    self.assertEqual(self.uncompleted(step, seed), [])

    def test_dnf_never_completes_the_step(self) -> None:
        """The default DNF is truncated until the step really fails."""
        for step in ('oll', 'pll', 'f2l'):
            for seed in (7, 42):
                with self.subTest(step=step, seed=seed):
                    self.assertEqual(self.uncompleted(step, seed, dnf=True), [])

    def test_dnf_drops_the_last_move(self) -> None:
        """A DNF without dnf_moves leaves the step short of a move."""
        _trainer, interface = self.build_attempt('oll', '01', seed=42)
        solved = interface.solution_algorithm({})
        dnf = interface.solution_algorithm({'outcome': 'dnf'})

        self.assertTrue(dnf)
        self.assertLess(len(dnf), len(solved))
        self.assertEqual(str(solved)[:len(str(dnf))], str(dnf))
        self.assertFalse(interface.completes_step(dnf))

    def test_only_faces_are_turned(self) -> None:
        """A cube senses neither a wide move nor a slice."""
        for step, code in (('oll', '57'), ('pll', 'Ua'), ('pll', 'Ga')):
            with self.subTest(step=step, code=code):
                _cube, interface = self.build_attempt(step, code)
                self.assertTrue(all(
                    move.is_face_move
                    for move in interface.solution_algorithm({})
                ))

    def test_dnf_moves_override(self) -> None:
        """A DNF naming its moves executes them instead."""
        _trainer, interface = self.build_attempt('oll', '01')

        self.assertEqual(
            str(interface.solution_algorithm(
                {'outcome': 'dnf', 'dnf_moves': 'F B'},
            )),
            'F B',
        )

    def test_gesture_is_read_in_the_user_frame(self) -> None:
        """A gesture means the face the trainer prints, not the cube one."""
        _trainer, interface = self.build_attempt(
            'oll', '01', orientation='DF',
        )

        self.assertEqual(
            interface.gesture_moves("U@0 U'@250"),
            [('D', 0), ("D'", 250)],
        )

    def test_no_auf_completes_the_step(self) -> None:
        """A solution completing nothing is executed as it is written."""
        _trainer, interface = self.build_attempt('oll', '01')
        solution = parse_moves("R U R'")
        with patch.object(interface, 'completes_step', return_value=False):
            self.assertEqual(
                str(interface.complete_execution(solution)), str(solution),
            )


class TestTrainerReplaySchedule(unittest.IsolatedAsyncioTestCase):
    """The attempts of a file, played on a cube that follows them."""

    async def play(self, *trainings: TrainerReplayDict, loop: bool) -> Mock:
        """
        Play attempts, every wait being over at once.

        Returns:
            What was done, in its order.

        """
        cube, interface = TestTrainerReplayDerivation.build_attempt(
            'oll', '01',
        )
        interface.replay = cast('TrainerReplayFileDict', {
            **deepcopy(VALID_TRAINER_REPLAY),
            'trainings': list(trainings), 'loop': loop,
        })
        done = Mock()
        with (
                patch('term_timer.bluetooth.replay.asyncio') as clock,
                patch.object(interface, 'wait_for_state', AsyncMock()),
                patch.object(interface, 'play_moves', AsyncMock()) as moves,
                patch.object(
                    interface, 'play_save_gesture', AsyncMock(),
                ) as gesture,
                patch.object(cube, 'stop_solve') as stop,
        ):
            clock.sleep = AsyncMock()
            for name, mock in (
                    ('moves', moves), ('gesture', gesture), ('stop', stop),
            ):
                done.attach_mock(mock, name)
            if loop:
                # The third setup is the first attempt again
                moves.side_effect = [None] * 4 + [asyncio.CancelledError]
                with self.assertRaises(asyncio.CancelledError):
                    await interface.run_schedule()
            else:
                await interface.run_schedule()

        return done

    async def test_attempts(self) -> None:
        """A key ends a DNF, and a gesture an attempt that has one."""
        done = await self.play(
            {'finish_moves': "U@0 U'@250"}, {'outcome': 'dnf'}, loop=False,
        )

        self.assertEqual(
            [name for name, *_ in done.mock_calls],
            ['moves', 'moves', 'gesture', 'moves', 'moves', 'stop'],
        )

    async def test_loop(self) -> None:
        """A file that loops comes back to its first attempt."""
        done = await self.play({}, {}, loop=True)

        self.assertEqual(done.moves.await_count, 5)


class TestMalformedFiles(unittest.IsolatedAsyncioTestCase):
    """What a file cannot say, and what a cube of no flavour cannot do."""

    def test_solves(self) -> None:
        """The entry at fault is named."""
        for solve, words in (
                ('R U', 'must be a JSON object'),
                ({**VALID_REPLAY['solves'][0], 'scramble_moves': 3},
                 '"scramble_moves" must be a string'),
        ):
            with self.subTest(words), self.assertRaisesRegex(
                    ReplayError, f'#1 {words}',
            ):
                validate_replay({**VALID_REPLAY, 'solves': [solve]})

    def test_device(self) -> None:
        """A device says its name and its versions."""
        device = {**VALID_REPLAY['device'], 'name': None}
        with self.assertRaisesRegex(ReplayError, 'string "name"'):
            validate_replay({**VALID_REPLAY, 'device': device})

    def test_trainings(self) -> None:
        """The attempt at fault is named."""
        for training, words in (
                ('R U', 'must be a JSON object'),
                ({'dnf_moves': 3}, '"dnf_moves" must be a string'),
                ({'pauses': 3}, '"pauses" must be a list'),
        ):
            with self.subTest(words), self.assertRaisesRegex(
                    ReplayError, f'#1 {words}',
            ):
                validate_trainer_replay(
                    {**VALID_TRAINER_REPLAY, 'trainings': [training]},
                )

    def test_pauses(self) -> None:
        """Pauses well written are kept as they are."""
        pauses = [[2, 0.5], [4, 1.0]]
        replay = validate_trainer_replay({
            **VALID_TRAINER_REPLAY,
            'trainings': [{'pauses': pauses}], 'loop': False,
        })
        self.assertEqual(replay['trainings'][0]['pauses'], pauses)

    async def test_no_flavour(self) -> None:
        """Commands are taken, but there is nothing to play."""
        interface = BaseReplayInterface(
            asyncio.Queue(), VALID_REPLAY['device'], StateStub(),
        )

        self.assertTrue(await interface.send_command('REQUEST_BATTERY'))
        with self.assertRaises(NotImplementedError):
            await interface.run_schedule()
