"""Tests for the routine command, and for what chains its steps."""
import contextlib
import json
import unittest
from argparse import Namespace
from collections.abc import Callable
from collections.abc import Generator
from contextlib import contextmanager
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from typing import cast
from unittest import mock

from rich.console import Console

from term_timer.client import routine as runner_mod
from term_timer.client.cube import CubeSource
from term_timer.client.drill import DrillClient
from term_timer.client.footer import Footer
from term_timer.client.keyboard import Key
from term_timer.client.race import DailyClient
from term_timer.client.race import GhostClient
from term_timer.client.routine import build_daily_client
from term_timer.client.routine import build_drill_client
from term_timer.client.routine import build_ghost_client
from term_timer.client.routine import build_solve_client
from term_timer.client.routine import build_train_client
from term_timer.client.terminal import HeldTerminal
from term_timer.client.train import TrainClient
from term_timer.config import CubeDevice
from term_timer.interface.design.screen import Screen
from term_timer.interface.design.theme import current_theme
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
        self.needed = False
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
        self.connected = self.needed = self.there
        self.gyroscope = use_gyroscope
        self.done.append(f'connect { device.label }')

        return self.there

    async def leave(self) -> None:
        """Let it go."""
        self.done.append('leave')


class ClientDouble:
    """The client of a step, over at once."""

    def __init__(self, cube: CubeDouble, **outcome: Any) -> None:  # ruff: ignore[any-type]
        """
        Prepare a client.

        Args:
            cube: The cube of the routine.
            outcome: Its exit ``code``, whether it is left ``waiting``
                for a cube, whether it ends ``manual``, and whether the
                cube is ``gone`` once it is over.

        """
        self.cube = cube
        self.outcome = outcome
        self.waiting = False
        self.options = Namespace(
            cube=3, free_play=False, countdown=0, metronome=0,
        )
        self.request = {'solves': 2}
        self.title = 'testing'
        self.footer = Footer('solve', self.options)

    def tell_session(self) -> None:
        """Name the session in the bar."""
        self.footer.tell(name=self.title)

    def tell_cube(self) -> None:
        """Tell nothing of the cube."""

    async def play(self) -> int:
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
        if self.outcome.keys() & {'waiting', 'manual', 'gone'}:
            self.cube.connected = False
        if self.outcome.get('manual'):
            self.cube.needed = False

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

    @staticmethod
    def listing(files: dict[str, str]) -> tuple[int, str, str]:
        """
        List the routines of a directory, in a file.

        Args:
            files: What each file holds, by name.

        Returns:
            The exit code, the output and the directory.

        """
        output = StringIO()
        with TemporaryDirectory() as directory, mock.patch(
                'term_timer.scripts.commands.routine.ROUTINES_DIRECTORY',
                Path(directory),
        ), mock.patch(
            'term_timer.scripts.commands.routine.SCREEN',
            Screen(Console(file=output)),
        ):
            for name, content in files.items():
                (Path(directory) / name).write_text(content, encoding='utf-8')
            code = list_routines()

        return code, output.getvalue(), directory

    def test_empty_directory_reports_nothing_found(self) -> None:
        """A routines directory holding nothing is reported as such."""
        code, output, directory = self.listing({})

        self.assertEqual(code, 0)
        self.assertEqual(output, f'No routine found in { directory }.\n')

    def test_unreadable_file_is_skipped(self) -> None:
        """A routine file no parser accepts is left out of the table."""
        code, output, directory = self.listing({
            'broken.json': '{',
            'daily.json': json.dumps({
                'comment': 'Warm up [bold]',
                'sessions': [{'type': 'solve', 'count': 2}],
            }),
            'bare.json': '{}',
        })

        self.assertEqual(code, 0)
        self.assertEqual(output.splitlines(), [
            f'# routine, { directory }',
            'Name   Steps  Comment',
            'bare       0  -',
            'daily      1  Warm up [bold]',
        ])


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
        self.output = StringIO()

    @property
    def printed(self) -> str:
        """Everything that was printed, as a single text."""
        return self.output.getvalue()


@contextmanager
def routine_doubles(
        outcomes: dict[str, dict[str, Any]] | None = None,
        *,
        there: bool = True,
        terminal: bool = True,
) -> Generator[RoutineRun]:
    """
    Replace the cube and the steps of a routine.

    Args:
        outcomes: How each type of step ends, by type.
        there: Whether the cube is found.
        terminal: Whether there are keys to read.

    Yields:
        The outcome to fill in.

    """
    run = RoutineRun(CubeDouble(there=there))
    screen = Screen(Console(file=run.output))
    outcomes = outcomes or {}

    def client(kind: str) -> Callable[..., ClientDouble]:
        def build(_config: SessionConfig, cube: CubeDouble) -> ClientDouble:
            run.steps.append(kind)
            return ClientDouble(cube, **outcomes.get(kind, {}))
        return build

    with (
            mock.patch.object(
                runner_mod, 'CubeSource', return_value=run.cube,
            ),
            mock.patch.object(runner_mod, 'keep_awake', run.wake_lock),
            mock.patch.object(runner_mod, 'SCREEN', screen),
            mock.patch('term_timer.scripts.commands.routine.SCREEN', screen),
            mock.patch.object(
                HeldTerminal, 'held', return_value=contextlib.nullcontext(),
            ),
            mock.patch('sys.stdin.isatty', return_value=terminal, create=True),
            mock.patch.dict(runner_mod.CLIENTS, {
                kind: client(kind) for kind in runner_mod.CLIENTS
            }),
    ):
        yield run


async def run_routine(
        *kinds: str,
        cube: CubeDevice | None = WEILONG,
        use_gyroscope: bool | None = None,
        **doubles: Any,  # ruff: ignore[any-type]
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
                ('testing', '{}', 0, 'No step defined in routine testing.'),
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
        self.assertIn('Step 1/1 solve testing, 2 times\n', printed)
        self.assertIn('Routine complete! 1 step · 00:00.0', printed)

    async def test_no_file_lists_the_routines(self) -> None:
        """Naming nothing shows what there is."""
        code, printed = await self.outcome('')
        self.assertEqual(code, 0)
        self.assertNotIn('Routine complete', printed)


class TestRoutineRunner(unittest.IsolatedAsyncioTestCase):
    """The steps, and the cube going from one to the next."""

    async def test_one_connection(self) -> None:
        """The cube is looked for once, and released at the end."""
        run = await run_routine(
            'solve', 'daily', 'train', 'ghost', 'drill', use_gyroscope=False,
        )

        self.assertEqual(run.code, 0)
        self.assertEqual(run.steps, [
            'solve', 'daily', 'train', 'ghost', 'drill',
        ])
        self.assertEqual(run.cube.done, ['connect weilong', 'leave'])
        self.assertIs(run.cube.gyroscope, False)  # ruff: ignore[boolean-positional-value-in-call]
        run.wake_lock.return_value.__exit__.assert_called_once()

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
        for kind, how in (
                ('solve', 'waiting'), ('train', 'waiting'),
                ('drill', 'waiting'), ('solve', 'gone'),
        ):
            with self.subTest(kind, how=how):
                run = await run_routine(
                    kind, 'daily', outcomes={kind: {how: True}},
                )
                self.assertEqual(run.code, 1)
                self.assertNotIn('daily', run.steps)
                self.assertIn('The cube is gone', run.printed)
                self.assertEqual(run.cube.done[-1], 'leave')

    async def test_cube_gone_at_the_end(self) -> None:
        """Nothing needs it any more once every step is over."""
        run = await run_routine(
            'solve', 'daily', outcomes={'daily': {'gone': True}},
        )
        self.assertEqual(run.code, 0)
        self.assertIn('Routine complete! 2 steps', run.printed)

    async def test_no_terminal(self) -> None:
        """Without a keyboard, nothing starts."""
        run = await run_routine('solve', terminal=False)
        self.assertEqual((run.code, run.steps), (1, []))
        self.assertEqual(run.printed, 'A routine needs a terminal.\n')

    async def test_going_on_by_hand(self) -> None:
        """The solver who gave the cube up is not stopped for it."""
        run = await run_routine(
            'solve', 'train', 'daily', outcomes={'solve': {'manual': True}},
        )
        self.assertEqual(run.code, 0)
        self.assertEqual(run.cube.done, ['connect weilong', 'leave'])

    async def test_step_refused(self) -> None:
        """A step that cannot be run ends the routine."""
        for kind in ('ghost', 'train', 'drill'):
            with self.subTest(kind):
                run = await run_routine(
                    kind, 'daily', outcomes={kind: {'code': 1}},
                )
                self.assertEqual(run.code, 1)
                self.assertNotIn('daily', run.steps)
                self.assertNotIn('Routine complete', run.printed)
                self.assertEqual(run.cube.done[-1], 'leave')

    async def test_between_two_steps(self) -> None:
        """Without a step under way, a key is lost and nothing is asked."""
        runner = runner_mod.RoutineRunner([], None)
        self.assertIsNone(runner.client)
        runner.on_typed(Key('q', 1))
        self.assertEqual(runner.draw_question(current_theme(), 80), [])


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
            client.request['date'], date.today().isoformat(),  # ruff: ignore[call-date-today]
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

    def test_drill(self) -> None:
        """A drill step says what its command line would."""
        client = build_drill_client({
            'algorithm': 'R U', 'count': 6, 'duration': 30, 'countdown': 3,
            'metronome': 1.5, 'show_stats': True,
        }, self.cube)
        self.assertIsInstance(client, DrillClient)
        self.assertTrue(client.chained)
        self.assertTrue(client.options.show_stats)
        self.assertEqual(client.options.metronome, 1.5)
        for name, value in (
                ('algorithm', 'R U'), ('solves', 6), ('duration', 30),
                ('countdown', 3), ('routine', True),
        ):
            self.assertEqual(client.request[name], value, name)


if __name__ == '__main__':
    unittest.main()
