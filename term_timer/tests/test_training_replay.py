"""
Trainings of the daemon against the ones of the former trainer.

``replays/former_trainer.json`` was made with the trainer of version 1,
before it was removed: scripted attempts on a clock and on seeds that are
frozen, with the case chosen, its scramble, the rating, the records and
the training file after each of them. The daemon has to give the very
same values, the FSRS cards included.

The cards were frozen with py-fsrs 6.3.1: what later versions compute
otherwise is computed here as it was then, for the replay alone. So is
the pre-AUF, that trainer missing the one of a PLL which needs a turn at
the end too, and looking for it from a solved cube after a failure.
"""
import asyncio
import json
import math
import random
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime
from datetime import timedelta
from datetime import tzinfo
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from typing import Any
from typing import ClassVar
from typing import Self
from unittest.mock import patch

from cubing_algs.algorithm import Algorithm
from cubing_algs.move import Move
from cubing_algs.solved_state import SOLVED_FACELETS_3x3x3
from cubing_algs.solver import facelets_to_facelets_algorithm
from cubing_algs.vcube import VCube
from fsrs import Rating
from fsrs import Scheduler
from fsrs.scheduler import FUZZ_RANGES
from fsrs.scheduler import STABILITY_MIN

from term_timer.daemon.options import read_request
from term_timer.daemon.settings import Settings
from term_timer.daemon.training import TrainingSession
from term_timer.engine.training import AUF_TURNS
from term_timer.engine.training import STEP_CONFIGS
from term_timer.engine.training import TrainingEngine
from term_timer.engine.training import build_reference_solution
from term_timer.engine.training import cube_in_hand
from term_timer.hosting.session import Party
from term_timer.methods.base import FaceletAnalyser
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import Kind

if TYPE_CHECKING:
    from cubing_algs.annotations import CubeOrientation

FROZEN = Path(__file__).with_name('replays') / 'former_trainer.json'

SETTINGS = Settings(
    countdown=0, show_steps=True, method='cf4op', orientation='UF',
    origins=frozenset(),
)

TERM = Party('c1', 'term')

MS = 1_000_000

VERDICTS = {'z': 'discard', 'r': 'retry'}


class FrozenDatetime(datetime):
    """The time of the script, wherever a card or a line asks for it."""

    at: ClassVar[float] = 0

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> Self:
        """
        Tell the time.

        Returns:
            The one the script is at.

        """
        return cls.fromtimestamp(cls.at, tz)


def former_fuzz(scheduler: Scheduler, *, interval: timedelta) -> timedelta:
    """
    Fuzz an interval as py-fsrs did before 6.3.3, which rounds it down.

    Args:
        scheduler: The scheduler of the cards.
        interval: The interval before the fuzz.

    Returns:
        The interval, rounded to the nearest day.

    """
    days = interval.days
    if days < FUZZ_RANGES[0]['start']:
        return interval

    delta = 1.0
    for reach in FUZZ_RANGES:
        delta += reach['factor'] * max(
            min(float(days), reach['end']) - reach['start'], 0.0,
        )
    longest = min(round(days + delta), scheduler.maximum_interval)
    shortest = min(max(2, round(days - delta)), longest)
    drawn = random.random()  # ruff: ignore[suspicious-non-cryptographic-random-usage]
    fuzzed = drawn * (longest - shortest + 1) + shortest

    return timedelta(days=min(round(fuzzed), scheduler.maximum_interval))


def former_short_term_stability(
        scheduler: Scheduler, *, stability: float, rating: Rating,
) -> float:
    """
    Rate again within a day as py-fsrs did before 6.3.2.

    Since then, a card rated hard does not lose stability either.

    Args:
        scheduler: The scheduler of the cards.
        stability: The stability of the card.
        rating: The rating given.

    Returns:
        The new stability.

    """
    weights = scheduler.parameters
    increase: float = (
        math.e ** (weights[17] * (rating - 3 + weights[18]))
        * stability ** -weights[19]
    )
    if rating in {Rating.Good, Rating.Easy}:
        increase = max(increase, 1.0)

    return max(stability * increase, STABILITY_MIN)


def former_pre_auf(
        step: str,
        facelets: str,
        orientation: 'CubeOrientation',
        solution: Algorithm,
) -> Move | None:
    """
    Find a pre-AUF as the former trainer did, blind to a turn at the end.

    Args:
        step: The step trained.
        facelets: The state of the case, in the cube frame.
        orientation: How the solver holds the cube, two faces.
        solution: The solution of the case.

    Returns:
        The pre-AUF, None when the solution alone or nothing does.

    """
    for turn in AUF_TURNS:
        cube = cube_in_hand(facelets, orientation)
        for moves in (turn, solution):
            cube.rotate(moves)
        if FaceletAnalyser().check_step(
                STEP_CONFIGS[step].step_code, cube.state, orientation,
        ):
            return Move(turn) if turn else None

    return None


def former_scramble_details(engine: TrainingEngine) -> dict[str, Any]:
    """
    Tell the solution of a case as the former trainer did.

    It took what is turned to reach the case for a scramble of a solved
    cube, even when the cube was not.

    Args:
        engine: The rules of the session, an attempt being presented.

    Returns:
        The solution of the case.

    """
    path = engine.current.scramble
    if engine.cube is not None and not engine.at_goal:
        path = facelets_to_facelets_algorithm(
            engine.cube.facelets, engine.current.facelets,
        )
    cube = VCube()
    cube.rotate(engine.reorient(path))
    engine.reference = build_reference_solution(
        engine.step, cube.state, 'UF', engine.solution,
    )

    return {'case': {'solution': str(engine.reference)}}


class Replay:
    """A scripted session, played on the daemon."""

    def __init__(self, scenario: dict[str, Any], directory: Path) -> None:
        """
        Prepare the session.

        Args:
            scenario: What was frozen.
            directory: Where the training files go.

        """
        self.scenario = scenario
        self.path = (
            directory / 'CFOP' / f'{ scenario["options"]["step"].upper() }.json'
        )
        if scenario['before']:
            self.path.parent.mkdir()
            self.path.write_text(json.dumps(scenario['before']), 'utf-8')

        self.told: list[tuple[str, dict[str, Any]]] = []
        self.worker = ThreadPoolExecutor(1)
        self.session = TrainingSession(
            'a1',
            read_request(
                Fields(scenario['options']), SETTINGS, Kind.TRAIN,
            ),
            worker=self.worker,
            publish=lambda _, topic, data, __: self.told.append(
                (topic, data),
            ),
            directory=directory,
        )

        # The former trainer waited before choosing a case, the daemon
        # chooses it as soon as the attempt before is over
        self.dates = [row['at'] for row in scenario['attempts']]
        self.follow_up = self.session.engine.next_attempt
        self.session.engine.next_attempt = self.next_attempt  # type: ignore[method-assign]

    def next_attempt(self) -> Any:  # ruff: ignore[any-type]
        """
        Go to the date of the next attempt, then on with it.

        Returns:
            What the engine says of it.

        """
        if self.dates:
            FrozenDatetime.at = self.dates.pop(0)

        return self.follow_up()

    def last(self, topic: str) -> dict[str, Any] | None:
        """
        Find the last event of a topic since the attempt began.

        Args:
            topic: The topic.

        Returns:
            Its data, None without any.

        """
        return next(
            (data for name, data in reversed(self.told) if name == topic),
            None,
        )

    async def feed(self, moves: str) -> None:
        """
        Turn the cube.

        Args:
            moves: The moves, with their date in milliseconds.

        """
        for timed in moves.split():
            move, _, date = timed.partition('@')
            topic = 'cube.rotation' if move[0] in 'xyz' else 'cube.move'
            await self.session.feed(TERM.cid, topic, Fields({
                'move': move, 'clock': int(date) * MS,
            }))

    async def play(self) -> list[dict[str, Any]]:
        """
        Play the script.

        Returns:
            What came of each attempt, spelled as it was frozen.

        """
        session = self.session
        await session.open(TERM)
        if self.scenario['cubed']:
            # What was drawn without a cube is presented again on it
            await session.attach(TERM, {}, SOLVED_FACELETS_3x3x3)

        rows = []
        for expected in self.scenario['attempts']:
            if expected.get('drained'):
                ended = self.last('session.end')
                rows.append({'drained': ended == {'reason': 'completed'}})
                break
            rows.append(await self.attempt(expected))

        self.worker.shutdown()

        return rows

    async def attempt(self, expected: dict[str, Any]) -> dict[str, Any]:
        """
        Make an attempt.

        Args:
            expected: What was frozen of it, its script included.

        Returns:
            What comes of it.

        """
        session, engine = self.session, self.session.engine
        scramble = self.last('session.scramble') or {}
        self.told.clear()

        if expected['do'] == 'skip':
            await session.act(engine.skip)
        else:
            await self.solve(expected)

        state = self.last('session.state') or {}
        asked = state['state'] == 'saving'
        if asked:
            FrozenDatetime.at = expected['settled_at']
            key = expected['key']
            rating = int(key) if key.isdigit() and state.get('ratings') else 0
            await session.act(lambda: engine.settle(
                VERDICTS.get(key, 'save'), rating=rating,
            ))

        written = (
            json.loads(self.path.read_text('utf-8'))
            if self.path.exists() else {}
        )
        case = scramble['case']

        return {
            'case': case['code'],
            'scramble': scramble['scramble'],
            'oriented': scramble['oriented'],
            'reference': case['solution'],
            'facelets': scramble['facelets'],
            'asked': asked,
            'train': self.last('session.train'),
            'records': [
                data for topic, data in self.told if topic == 'session.record'
            ],
            'entry': written.get(case['code']),
        }

    async def solve(self, expected: dict[str, Any]) -> None:
        """
        Go from the scramble to the stop.

        Args:
            expected: The script of the attempt.

        """
        session, engine = self.session, self.session.engine
        if not self.scenario['cubed']:
            started = expected['start'] * MS
            await session.act(lambda: engine.scrambled(started))
            await session.act(lambda: engine.start(TERM.cid, started))
        else:
            await self.feed(expected['scramble_moves'])
            if expected['do'] == 'misfire':
                await session.act(lambda: engine.start(TERM.cid, 1))
                await session.act(lambda: engine.stop(TERM.cid, 2))
                return

        FrozenDatetime.at = expected['stopped_at']
        await self.feed(expected.get('moves', ''))
        if 'stop' in expected:
            await session.act(
                lambda: engine.stop(TERM.cid, expected['stop'] * MS),
            )


class TestFormerTrainer(unittest.TestCase):
    """The daemon trains as version 1 did, to the last digit of a card."""

    maxDiff = None

    def play(
            self, name: str, scenario: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """
        Play a scenario on its frozen clock and seeds.

        Args:
            name: Its name.
            scenario: What was frozen.

        Returns:
            What came of the attempts, and the training file.

        """
        random.seed(scenario['random'])
        frozen_time = SimpleNamespace(
            time=lambda: FrozenDatetime.at, monotonic_ns=time.monotonic_ns,
        )
        with (
                self.subTest(scenario=name),
                tempfile.TemporaryDirectory() as directory,
                ExitStack() as patches,
        ):
            for target in (
                    'fsrs.card.datetime', 'fsrs.scheduler.datetime',
                    'term_timer.fsrs.scheduler.datetime',
                    'term_timer.formatter.datetime',
            ):
                patches.enter_context(patch(target, FrozenDatetime))
            patches.enter_context(
                patch('term_timer.hosting.session.time', frozen_time),
            )
            patches.enter_context(
                patch('term_timer.solve.CUBE_ORIENTATION', 'DF'),
            )
            patches.enter_context(patch(
                'term_timer.engine.training.compute_pre_auf', former_pre_auf,
            ))
            patches.enter_context(patch.object(
                TrainingEngine, 'scramble_details', former_scramble_details,
            ))
            patches.enter_context(patch(
                'term_timer.config.STATS_SESSION_SERIES',
                [('mo', 3), ('ao', 5), ('ao', 12)],
            ))
            for method, former in (
                    ('_get_fuzzed_interval', former_fuzz),
                    ('_short_term_stability', former_short_term_stability),
            ):
                patches.enter_context(
                    patch.object(Scheduler, method, former),
                )
            replay = Replay(scenario, Path(directory))
            rows = asyncio.run(replay.play())

            return rows, (
                json.loads(replay.path.read_text('utf-8'))
                if replay.path.exists() else {}
            )

        return [], {}

    def test_same_trainings(self) -> None:
        """Cases, scrambles, ratings, records and files are the same."""
        frozen = json.loads(FROZEN.read_text('utf-8'))
        self.assertEqual(len(frozen), 21)

        for name, scenario in frozen.items():
            rows, after = self.play(name, scenario)
            discarded = 0

            for rank, (row, expected) in enumerate(
                    zip(rows, scenario['attempts'], strict=True), 1,
            ):
                with self.subTest(scenario=name, attempt=rank):
                    if 'drained' in expected:
                        self.assertTrue(row['drained'])
                        continue
                    self.compare(row, expected, discarded)
                    # A discarded attempt used to take a rank
                    discarded += (
                        expected['asked'] and expected['key'] == 'z'
                    )

            with self.subTest(scenario=name):
                self.assertEqual(after, scenario['after'])

    def compare(
            self, row: dict[str, Any], expected: dict[str, Any],
            discarded: int,
    ) -> None:
        """
        Compare an attempt to the frozen one.

        Args:
            row: What came of it.
            expected: What was frozen.
            discarded: Attempts discarded before it.

        """
        for field in (
                'case', 'scramble', 'oriented', 'reference', 'asked', 'entry',
        ):
            self.assertEqual(row[field], expected[field], field)
        if 'facelets' in expected:
            self.assertEqual(row['facelets'], expected['facelets'])

        train = row['train']
        if train is not None:
            card = train.pop('card')
            self.assertEqual(
                card and card['due'],
                card and row['entry']['fsrs']['due'],
            )
        ranked = [data for data in (
            expected['train'], *expected['records'],
        ) if data]
        for data in ranked:
            data['counter'] -= discarded
        self.assertEqual(train, expected['train'])
        self.assertEqual(row['records'], expected['records'])
