"""Tests for the routine command, and for what chains its steps."""
import asyncio
import json
import unittest
from argparse import Namespace
from collections.abc import Callable
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from typing import cast
from unittest import mock

from cubing_algs.exceptions import InvalidMoveError
from rich.console import Console

from term_timer.client import routine as runner_mod
from term_timer.client.cube import CubeSource
from term_timer.client.race import DailyClient
from term_timer.client.race import GhostClient
from term_timer.client.routine import build_daily_client
from term_timer.client.routine import build_ghost_client
from term_timer.client.routine import build_solve_client
from term_timer.client.routine import build_train_client
from term_timer.client.train import TrainClient
from term_timer.config import CubeDevice
from term_timer.exceptions import CubeDisconnectedError
from term_timer.routine import SessionConfig
from term_timer.routine import display_flag
from term_timer.routine import step_options
from term_timer.scripts.commands.routine import list_routines
from term_timer.scripts.commands.routine import routine

DAY = '2026-08-09'

WEILONG = CubeDevice(
    label='weilong', address='11:22:33:44:55:77', use_gyroscope=False,
)


class CubeDouble:
    """A cube counting what is done of it."""

    def __init__(self, *, there: bool = True) -> None:
        """
        Prepare a cube.

        Args:
            there: Whether it is found once looked for.

        """
        self.there = there
        self.connected = False
        self.sought = False
        self.done: list[str] = []
        self.gyroscope: bool | None = None

    async def connect(
            self, device: CubeDevice, *, use_gyroscope: bool | None = None,
    ) -> bool:
        """
        Look for the cube.

        Returns:
            Whether it is there.

        """
        self.sought = True
        self.connected = self.there
        self.gyroscope = use_gyroscope
        self.done.append(f'connect { device.label }')

        return self.there

    async def lend(self, trainer: 'TrainingDouble') -> None:
        """Give it to a training."""
        self.done.append('lend')
        if self.connected:
            trainer.bluetooth_interface = object()

    async def take_back(self, trainer: 'TrainingDouble') -> None:
        """Get it back, unless the training lost it."""
        self.done.append('take back')
        self.connected = not trainer.loses_cube

    async def leave(self) -> None:
        """Let it go."""
        self.done.append('leave')


class TrainingDouble:
    """A training that is over at once."""

    def __init__(
            self, *, failure: Exception | None = None,
            loses_cube: bool = False,
    ) -> None:
        """
        Prepare a training.

        Args:
            failure: What it raises.
            loses_cube: Whether the cube is gone after it.

        """
        self.failure = failure
        self.loses_cube = loses_cube
        self.bluetooth_interface: object | None = None


class ClientDouble:
    """The client of a step, over at once."""

    def __init__(self, cube: CubeDouble, **outcome: Any) -> None:  # noqa: ANN401
        """
        Prepare a client.

        Args:
            cube: The cube of the routine.
            outcome: Its exit ``code``, whether it is left ``waiting``
                for a cube, and whether it ends ``manual``.

        """
        self.cube = cube
        self.outcome = outcome
        self.waiting = False
        self.options = Namespace()

    async def run(self) -> int:
        """
        Run the step, looking for the cube when nobody did.

        Returns:
            Its exit code.

        """
        if self.options.bluetooth is not None and not self.cube.sought:
            await self.cube.connect(
                self.options.bluetooth,
                use_gyroscope=self.options.use_gyroscope,
            )
        self.waiting = self.outcome.get('waiting', False)
        if self.waiting or self.outcome.get('manual'):
            self.cube.connected = False

        return int(self.outcome.get('code', 0))


class TestDisplayFlag(unittest.TestCase):
    """Tests for the display toggles a routine step resolves."""

    def test_the_step_wins_over_the_configuration(self) -> None:
        """A step saying what it wants to see is obeyed."""
        session: SessionConfig = {'show_doctor': True}

        self.assertTrue(
            display_flag(session, 'show_doctor', 'doctor', {'doctor': False}),
        )

    def test_a_silent_step_falls_back_on_the_configuration(self) -> None:
        """A step saying nothing is displayed the configured way."""
        self.assertFalse(
            display_flag({}, 'show_doctor', 'doctor', {'doctor': False}),
        )

    def test_an_unconfigured_toggle_is_on(self) -> None:
        """A toggle nothing names anywhere is displayed."""
        self.assertTrue(display_flag({}, 'show_doctor', 'doctor', {}))

    def test_steps_falls_back_on_the_timer_section(self) -> None:
        """A step saying nothing about steps follows the timer config."""
        with mock.patch(
                'term_timer.routine.TIMER_CONFIG', {'steps': True},
        ):
            options = step_options({})

        self.assertTrue(options.show_steps)

    def test_steps_follows_a_timer_section_refusing_them(self) -> None:
        """A configuration hiding the steps hides them in a routine too."""
        with mock.patch(
                'term_timer.routine.TIMER_CONFIG', {'steps': False},
        ):
            options = step_options({})

        self.assertFalse(options.show_steps)


class TestListRoutines(unittest.TestCase):
    """Tests for the listing of the available routine files."""

    def test_empty_directory_reports_nothing_found(self) -> None:
        """A routines directory holding nothing is reported as such."""
        with TemporaryDirectory() as directory, mock.patch(
                'term_timer.scripts.commands.routine.ROUTINES_DIRECTORY',
                Path(directory),
        ), mock.patch(
            'term_timer.scripts.commands.routine.console',
        ) as printer:
            code = list_routines()

        self.assertEqual(code, 0)
        self.assertIn('No routines found', printer.print.call_args.args[0])

    def test_unreadable_file_is_skipped(self) -> None:
        """A routine file no parser accepts is left out of the table."""
        with TemporaryDirectory() as directory:
            path = Path(directory)
            (path / 'broken.json').write_text('{', encoding='utf-8')
            (path / 'daily.json').write_text(
                json.dumps(
                    {
                        'comment': 'Warm up',
                        'sessions': [{'type': 'solve', 'count': 2}],
                    },
                ),
                encoding='utf-8',
            )

            with mock.patch(
                    'term_timer.scripts.commands.routine.ROUTINES_DIRECTORY',
                    path,
            ), mock.patch(
                'term_timer.scripts.commands.routine.console',
            ) as printer:
                code = list_routines()

        self.assertEqual(code, 0)

        recorder = Console(width=200)
        with recorder.capture() as capture:
            recorder.print(printer.print.call_args.args[0])
        rendered = capture.get()

        self.assertIn('daily', rendered)
        self.assertIn('Warm up', rendered)
        self.assertNotIn('broken', rendered)


def routine_options(
        cube: CubeDevice | None = None,
        *,
        use_gyroscope: bool | None = None,
        routine_file: str = '',
) -> Namespace:
    """
    Build the options a routine command is given.

    Args:
        cube: The cube the command line designates, None to run
            without one.
        use_gyroscope: The gyroscope setting the command line forces,
            None to leave the choice to the cube.
        routine_file: The routine to run, empty to list them.

    Returns:
        The options namespace the command reads.

    """
    return Namespace(
        routine_file=routine_file,
        bluetooth=cube,
        use_gyroscope=use_gyroscope,
    )


class RoutineRun:
    """The outcome of a routine, and what it did."""

    def __init__(self, cube: CubeDouble) -> None:
        """
        Prepare an outcome.

        Args:
            cube: The cube of the routine.

        """
        self.cube = cube
        self.code = 0
        self.steps: list[str] = []
        self.wake_lock = mock.MagicMock()
        self.console = mock.MagicMock()

    @property
    def printed(self) -> str:
        """Everything that was printed, as a single text."""
        return ' '.join(
            str(argument)
            for call in self.console.print.call_args_list
            for argument in call.args
        )


@contextmanager
def routine_doubles(
        outcomes: dict[str, dict[str, Any]] | None = None,
        *,
        there: bool = True,
) -> Iterator[RoutineRun]:
    """
    Replace the cube and the steps of a routine.

    Args:
        outcomes: How each type of step ends, by type.
        there: Whether the cube is found.

    Yields:
        The outcome to fill in.

    """
    run = RoutineRun(CubeDouble(there=there))
    outcomes = outcomes or {}

    def client(kind: str) -> Callable[..., ClientDouble]:
        def build(_config: SessionConfig, cube: CubeDouble) -> ClientDouble:
            run.steps.append(kind)
            return ClientDouble(cube, **outcomes.get(kind, {}))
        return build

    def training(kind: str) -> Callable[..., TrainingDouble]:
        def build(_config: SessionConfig) -> TrainingDouble:
            run.steps.append(kind)
            outcome = dict(outcomes.get(kind, {}))
            if (error := outcome.pop('refusal', None)):
                raise error
            return TrainingDouble(**outcome)
        return build

    async def train(
            instance: TrainingDouble, count: int, *, show_stats: bool,
    ) -> None:
        await asyncio.sleep(0)
        run.steps.append(f'x{ count }{ " stats" if show_stats else "" }')
        if instance.failure is not None:
            raise instance.failure

    with (
            mock.patch.object(
                runner_mod, 'CubeSource', return_value=run.cube,
            ),
            mock.patch.object(runner_mod, 'keep_awake', run.wake_lock),
            mock.patch.object(runner_mod, 'run_session', train),
            mock.patch.object(runner_mod, 'console', run.console),
            mock.patch(
                'term_timer.scripts.commands.routine.console', run.console,
            ),
            mock.patch.dict(runner_mod.CLIENTS, {
                kind: client(kind) for kind in runner_mod.CLIENTS
            }),
            mock.patch.dict(runner_mod.TRAININGS, {
                kind: training(kind) for kind in runner_mod.TRAININGS
            }),
    ):
        yield run


async def run_routine(
        *kinds: str,
        cube: CubeDevice | None = WEILONG,
        use_gyroscope: bool | None = None,
        **doubles: Any,  # noqa: ANN401
) -> RoutineRun:
    """
    Run a routine file made of steps of these types, twice each.

    Returns:
        The outcome.

    """
    with TemporaryDirectory() as directory, routine_doubles(
            **doubles,
    ) as run:
        path = Path(directory) / 'testing.json'
        path.write_text(json.dumps({'sessions': [
            {'type': kind, 'count': 2, 'show_stats': True} for kind in kinds
        ]}), encoding='utf-8')
        run.code = await routine(routine_options(
            cube, use_gyroscope=use_gyroscope, routine_file=str(path),
        ))

    return run


class TestRoutineFile(unittest.IsolatedAsyncioTestCase):
    """Finding a routine, and reading it."""

    @staticmethod
    async def outcome(
            name: str, content: str = '',
    ) -> tuple[int, str]:
        """
        Run a routine of the directory of the routines.

        Args:
            name: What is typed.
            content: What ``testing.json`` holds.

        Returns:
            The exit code and what was printed.

        """
        with TemporaryDirectory() as directory, routine_doubles() as run:
            path = Path(directory)
            (path / 'testing.json').write_text(content, encoding='utf-8')
            with mock.patch(
                    'term_timer.scripts.commands.routine.ROUTINES_DIRECTORY',
                    path,
            ):
                code = await routine(routine_options(routine_file=name))

        return code, run.printed

    async def test_failures(self) -> None:
        """Nothing to run is said, and what is wrong is a failure."""
        for name, content, code, message in (
                ('/nowhere/missing.json', '', 1, 'Routine not found'),
                ('missing', '', 1, 'Routine not found'),
                ('testing', '{ not json', 1, 'Unreadable routine'),
                ('testing', '{}', 0, 'No sessions defined'),
                (
                    'testing', '{"sessions": [{"type": "nap"}]}',
                    1, 'Unknown session type: nap',
                ),
        ):
            with self.subTest(name, content=content):
                found, printed = await self.outcome(name, content)
                self.assertEqual(found, code)
                self.assertIn(message, printed)

    async def test_bare_name(self) -> None:
        """A name is looked for in the directory."""
        code, printed = await self.outcome(
            'testing', '{"sessions": [{"type": "solve"}]}',
        )
        self.assertEqual(code, 0)
        self.assertIn('Routine 1/1: Solve', printed)
        self.assertIn('Routine complete', printed)

    async def test_no_file_lists_the_routines(self) -> None:
        """Naming nothing shows what there is."""
        code, printed = await self.outcome('')
        self.assertEqual(code, 0)
        self.assertNotIn('Routine complete', printed)


class TestRoutineRunner(unittest.IsolatedAsyncioTestCase):
    """The steps, and the cube going from one to the next."""

    async def test_one_connection(self) -> None:
        """The cube is looked for once, lent, and released at the end."""
        run = await run_routine(
            'solve', 'daily', 'train', 'ghost', 'drill', use_gyroscope=False,
        )

        self.assertEqual(run.code, 0)
        self.assertEqual(run.steps, [
            'solve', 'daily', 'train', 'ghost', 'drill', 'x2 stats',
        ])
        self.assertEqual(run.cube.done, [
            'connect weilong', 'lend', 'take back', 'leave',
        ])
        self.assertIs(run.cube.gyroscope, False)  # noqa: FBT003
        run.wake_lock.return_value.__exit__.assert_called_once()

    async def test_drill_first(self) -> None:
        """A routine beginning with a drill connects as well."""
        run = await run_routine('drill', 'solve')

        self.assertEqual(
            run.cube.done,
            ['connect weilong', 'lend', 'take back', 'leave'],
        )

    async def test_no_cube(self) -> None:
        """Without a cube, or without finding it, all goes by hand."""
        run = await run_routine('train', 'solve', cube=None)
        self.assertEqual(run.code, 0)
        self.assertEqual(run.cube.done, ['leave'])

        run = await run_routine('train', 'solve', 'drill', there=False)
        self.assertEqual(run.code, 0)
        self.assertEqual(run.cube.done, ['connect weilong', 'leave'])

    async def test_cube_lost(self) -> None:
        """A routine whose cube is gone does not go on without it."""
        for kind, outcome in (
                ('solve', {'waiting': True}),
                ('train', {'waiting': True}),
                ('drill', {'loses_cube': True}),
                (
                    'drill',
                    {'failure': CubeDisconnectedError('Cube disconnected')},
                ),
        ):
            with self.subTest(kind, outcome=outcome):
                run = await run_routine(
                    kind, 'daily', outcomes={kind: outcome},
                )
                self.assertEqual(run.code, 1)
                self.assertNotIn('daily', run.steps)
                self.assertIn('Cube disconnected', run.printed)
                self.assertEqual(run.cube.done[-1], 'leave')

    async def test_going_on_by_hand(self) -> None:
        """The solver who gave the cube up is not stopped for it."""
        run = await run_routine(
            'solve', 'train', 'daily', outcomes={'solve': {'manual': True}},
        )
        self.assertEqual(run.code, 0)
        self.assertEqual(run.cube.done, ['connect weilong', 'leave'])

    async def test_step_refused(self) -> None:
        """A step that cannot be run ends the routine."""
        for kind, outcome in (
                ('ghost', {'code': 1}),
                ('train', {'code': 1}),
                ('drill', {'refusal': InvalidMoveError('Q is no move')}),
                ('drill', {'failure': InvalidMoveError('Q is no move')}),
        ):
            with self.subTest(kind):
                run = await run_routine(
                    kind, 'daily', outcomes={kind: outcome},
                )
                self.assertEqual(run.code, 1)
                self.assertNotIn('daily', run.steps)
                self.assertNotIn('Routine complete', run.printed)
                self.assertEqual(run.cube.done[-1], 'leave')


class TestStepClients(unittest.TestCase):
    """What a step asks the daemon for."""

    def setUp(self) -> None:
        """Prepare a cube."""
        self.cube = CubeSource()

    def test_solve(self) -> None:
        """A solving step has the session it names."""
        client = build_solve_client(
            {'session': 'soir', 'count': 4, 'easy_cross': True}, self.cube,
        )
        self.assertTrue(client.chained)
        self.assertEqual(client.request['session'], 'soir')
        self.assertEqual(client.request['solves'], 4)
        self.assertTrue(client.request['easy_cross'])
        self.assertTrue(client.request['routine'])

    def test_daily(self) -> None:
        """A daily step is the one of today, unless it says otherwise."""
        client = build_daily_client({}, self.cube)
        self.assertIsInstance(client, DailyClient)
        self.assertEqual(
            client.request['date'], date.today().isoformat(),  # noqa: DTZ011
        )
        self.assertTrue(client.request['routine'])
        self.assertEqual(
            build_daily_client({'date': DAY}, self.cube).request['date'], DAY,
        )

    def test_ghost(self) -> None:
        """A ghost step names its scramble by its key, even all digits."""
        client = build_ghost_client(
            cast('SessionConfig', {'reference': 1234, 'count': 1}),
            self.cube,
        )
        self.assertIsInstance(client, GhostClient)
        self.assertEqual(client.request['reference'], '1234')
        self.assertEqual(client.request['solves'], 1)
        self.assertNotIn('sessions', client.request)

    def test_train(self) -> None:
        """A training step says what its command line would."""
        client = build_train_client({
            'step': 'pll', 'count': 4, 'states': ['review'],
            'new_cases_limit': 2, 'show_solution': True,
        }, self.cube)
        self.assertIsInstance(client, TrainClient)
        self.assertTrue(client.chained)
        self.assertTrue(client.options.show_solution)
        for name, value in (
                ('step', 'pll'), ('solves', 4), ('state', ['review']),
                ('new_cases', 2), ('cases', []), ('oldest', 0),
                ('routine', True),
        ):
            self.assertEqual(client.request[name], value, name)


if __name__ == '__main__':
    unittest.main()
