"""Tests for the bottom of a session: its keys and its status bar."""
import asyncio
import signal
import unittest
from argparse import Namespace
from collections.abc import Generator
from contextlib import contextmanager
from functools import partial
from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import Mock
from unittest.mock import patch

from term_timer.arguments import get_parser
from term_timer.client.drill import DrillClient
from term_timer.client.footer import Footer
from term_timer.client.footer import lost_keys
from term_timer.client.footer import session_keys
from term_timer.client.race import DailyClient
from term_timer.client.race import GhostClient
from term_timer.client.request import drill_request
from term_timer.client.request import race_request
from term_timer.client.request import session_request
from term_timer.client.request import training_request
from term_timer.client.screen import SolveScreen
from term_timer.client.solve import SolveClient
from term_timer.client.terminal import HeldTerminal
from term_timer.client.train import TrainClient
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import TerminalTheme
from term_timer.interface.screens.cube import CubeReport
from term_timer.interface.screens.cube import draw_connected
from term_timer.interface.screens.cube import plain_connected
from term_timer.tests.test_interface_design_session import Window
from term_timer.tests.test_interface_screens import ScreenTestCase

READY: dict[str, list[str]] = {'session.close': []}


def parse(*arguments: str) -> Namespace:
    """
    Parse a command line, nothing coming from a configuration.

    Returns:
        Its options.

    """
    options = get_parser().parse_args(arguments)
    options.metronome = 0
    if arguments[0] != 'train':
        options.countdown = 0

    return options


def build_client(*arguments: str) -> SolveClient:
    """
    Build the client of a command, its daemon answering nothing.

    Returns:
        The client.

    """
    options = parse(*(arguments or ('solve',)))
    if options.command == 'train':
        client: SolveClient = TrainClient(options, training_request(options))
    elif options.command == 'drill':
        client = DrillClient(options, drill_request(options))
    elif options.command == 'daily':
        client = DailyClient(options, race_request(options))
    elif options.command == 'ghost':
        client = GhostClient(options, race_request(options))
    else:
        client = SolveClient(options, session_request(options, '', []))
    client.daemon.request = AsyncMock(  # type: ignore[method-assign]
        return_value={},
    )

    return client


@contextmanager
def seen(client: SolveClient, rows: int = 20) -> Generator[Window]:
    """
    Show the screen of a client in a window.

    Yields:
        The window.

    """
    window = Window(rows, 100)
    with (
            patch(
                'term_timer.interface.design.screen.os.get_terminal_size',
                window.size,
            ),
            patch('sys.stdout', window), patch('sys.stderr', window),
            patch('term_timer.interface.sounds.SoundPlayer.post'),
            client.screen.pinned(),
    ):
        yield window


class TestKeys(unittest.TestCase):
    """The keys come from what the daemon takes."""

    def test_states(self) -> None:
        """Each state has its own."""
        for accepts, keys in (
                (
                    {'attempt.scrambled': [], 'attempt.skip': [], **READY},
                    ['any key Scrambled', 'q Quit'],
                ),
                (
                    {'attempt.skip': [], **READY}, ['any key Skip', 'q Quit'],
                ),
                (
                    {'attempt.start': [], **READY},
                    ['any key Start', 'q Quit'],
                ),
                # Any key stops the time, q included
                ({'attempt.stop': [], **READY}, ['any key Stop']),
                (READY, ['q Quit']),
                ({}, []),
        ):
            with self.subTest(keys):
                self.assertEqual(
                    [f'{ key } { label }' for key, label, _
                     in session_keys(accepts)],
                    keys,
                )

    def test_scrambled(self) -> None:
        """Without an inspection, the same key starts the time too."""
        accepts: dict[str, list[str]] = {'attempt.scrambled': [], **READY}
        for command in ('solve', 'train'):
            for countdown, label in ((0, 'Scrambled & start'),
                                     (15, 'Scrambled')):
                with self.subTest(command, countdown=countdown):
                    client = build_client(command)
                    client.options.countdown = countdown
                    client.state, client.accepts = 'scrambling', accepts
                    client.offer_keys()
                    self.assertEqual(client.footer.offered[0].label, label)

    def test_rating_by_hand(self) -> None:
        """An attempt nothing rates would leave its card as it was."""
        ratings = [1, 2, 3, 4]
        saving = ['any key', 'r', 'z', 'k', 'q', '?']
        for rating, offered, keys in (
                # Timed by hand, then on a cube with manual ratings
                ({}, ratings, ['1-4', *saving[1:]]),
                ({'applied': False}, ratings, ['1-4', *saving[1:]]),
                ({'applied': True}, ratings, ['1-4', *saving]),
                # Free play, and a failure
                ({}, [], saving),
                ({'applied': True}, [], saving),
        ):
            with self.subTest(rating, offered=offered):
                client = build_client('train')
                assert isinstance(client, TrainClient)  # ruff: ignore[assert]
                client.state, client.ratings = 'saving', offered
                client.accepts = {
                    'attempt.settle': ['save', 'discard', 'retry'], **READY,
                }
                client.screen.rating = rating
                client.offer_keys()
                self.assertEqual(
                    [key.key for key in client.footer.offered], keys,
                )

    def test_decisions(self) -> None:
        """Only the verdicts offered, the ratings first."""
        for verdicts, ratings, keys in (
                (
                    ['save', 'discard', 'retry', 'dnf', 'plus_two'], [],
                    ['any key', 'd', '2', 'r', 'z', 'k', 'q', '?'],
                ),
                (['save', 'discard'], [], ['any key', 'z', 'k', 'q', '?']),
                (
                    ['save', 'discard', 'retry'], [1, 2, 3, 4],
                    ['1-4', 'any key', 'r', 'z', 'k', 'q', '?'],
                ),
        ):
            with self.subTest(verdicts, ratings=ratings):
                self.assertEqual(
                    [key.key for key in session_keys(
                        {'attempt.settle': verdicts, **READY}, ratings,
                    )],
                    keys,
                )


class TestFooter(ScreenTestCase):
    """What is drawn at the bottom."""

    def test_widths(self) -> None:
        """The bar holds on one line, and no key is lost."""
        footer = Footer('solve', parse('solve'))
        footer.offer(session_keys({
            'attempt.settle': ['save', 'dnf', 'plus_two', 'retry', 'discard'],
        }), cubed=True)

        for width, text in self.draw_all(footer.draw_keys).items():
            for label in ('Save & next', 'DNF', '+2', 'Discard & quit', '?'):
                self.assertIn(label, text)
            self.assertEqual('↺' in text, width >= 80)

        footer.offer(footer.offered, cubed=False)
        theme = TerminalTheme('nuit', {})
        lines = [str(line) for line in footer.draw(theme, 160)]
        self.assertNotIn('↺', lines[0])
        self.assertEqual(len(lines[-1]), 160)
        self.assertIn('SOLVE', lines[-1])

    def test_no_key(self) -> None:
        """While nobody reads them, the bar is alone."""
        footer = Footer('solve', parse('solve'))
        self.assertEqual(
            len(footer.draw(TerminalTheme('nuit', {}), 80)), 1,
        )

    def test_told_once(self) -> None:
        """What did not change is not drawn again."""
        footer = Footer('solve', parse('solve'))
        with patch.object(SCREEN, 'refresh') as refresh:
            for _ in range(2):
                footer.tell(name='evening')
                footer.offer(lost_keys('m'), cubed=False)
        self.assertEqual(refresh.call_count, 2)


class TestBar(unittest.TestCase):
    """What the options of a command become in the status bar."""

    @staticmethod
    def bar(client: SolveClient) -> str:
        """
        Draw the bar of a client.

        Returns:
            Its text.

        """
        client.tell_session()
        client.tell_cube()
        line = client.footer.draw(TerminalTheme('nuit', {}), 160)[-1]

        return ' '.join(str(line).split())

    def test_commands(self) -> None:
        """Each kind of session has its name and its count."""
        daily = {'name': '2026-08-09'}
        ghost = {'name': 'R U', 'race': {'label': '#500'}}
        for arguments, info, bar in (
                (('solve', '10'), {}, 'SOLVE · default · 3x3x3 · 1/10'),
                (('solve', '-c', '7'), {'name': 'big'}, 'big · 7x7x7 · #41'),
                (('solve', '-f'), {}, 'SOLVE · 3x3x3 · #41 · FREE PLAY'),
                (('daily',), daily, 'DAILY · 2026-08-09 · 3x3x3 · #41'),
                (('ghost', '1'), ghost, 'GHOST · #500 · 3x3x3 · #41'),
                (('train', '-s', 'pll'), {}, 'TRAIN · CFOP/PLL · 3x3x3 · #41'),
                (
                    ('drill', "R U R'", '-t', '12'), {},
                    "DRILL · R U R' · 3x3x3 · 0/12",
                ),
                (('drill', "R U R'"), {}, "DRILL · R U R' · 3x3x3 · #41"),
        ):
            with self.subTest(arguments):
                client = build_client(*arguments)
                client.info = info
                client.screen.counter = 41
                self.assertIn(bar, self.bar(client))

    def test_times(self) -> None:
        """The inspection and the metronome are recalled."""
        options = parse('solve')
        options.countdown, options.metronome = 15, 0.5
        bar = str(Footer('solve', options).draw(
            TerminalTheme('nuit', {}), 160,
        )[-1])
        self.assertIn('inspection 15s', bar)
        self.assertIn('♩ 0.5s', bar)

    def test_attempts_of_another_client(self) -> None:
        """How many it made before being killed is unknown."""
        client = build_client('solve', '10')
        client.screen.counter = 41
        client.inherited = True
        self.assertIn('#41', self.bar(client))

    def test_last_attempt(self) -> None:
        """Nothing follows the last one."""
        client = build_client('solve', '2')
        client.attempts = 2
        self.assertIn('2/2', self.bar(client))

    def test_cube(self) -> None:
        """Its name, its battery and its gyroscope, then its loss."""
        client = build_client()
        self.assertIn('keyboard', self.bar(client))

        interface = Mock()
        interface.client.name = 'GAN12'
        interface.driver.use_gyroscope = True
        client.cube.bluetooth_interface = interface
        client.cube.followed = Mock()
        client.cube.bluetooth_device = client.cube.bluetooth_device.__class__(
            label='',
        )
        client.cube.bluetooth_hardware = {
            'battery_level': 12, 'gyroscope_enabled': True,
        }
        self.assertIn('● GAN12 · ▲ 12% · gyro', self.bar(client))

        tracker = client.cube.tracker
        client.cube.orientation = 'DF'
        client.cube.described = {'cube.hold': {}}
        for hold, sure, told in (
                ('DF', False, 'gyro DF?'), ('DF', True, 'gyro DF'),
                ('UR', True, 'gyro ▲ UR'), ('DR', False, 'gyro ▲ DR?'),
        ):
            tracker.hold, tracker.sure = hold, sure
            self.assertEqual(self.bar(client).split(' · ')[-1].strip(), told)

        interface.driver.use_gyroscope = False
        self.assertNotIn('gyro', self.bar(client))

        client.waiting = True
        client.cube.followed = None
        self.assertIn('✕ cube gone', self.bar(client))


class TestScreen(unittest.IsolatedAsyncioTestCase):
    """The keys and the bar of a client, in a terminal."""

    @staticmethod
    def state(name: str, *commands: str, **data: Any) -> dict[str, Any]:  # ruff: ignore[any-type]
        """
        Tell a state as the daemon does.

        Returns:
            The state.

        """
        accepts: dict[str, list[str]] = {command: [] for command in commands}

        return {
            'state': name, 'counter': 1,
            'accepts': {**accepts, 'session.close': []}, **data,
        }

    async def test_cube_lost(self) -> None:
        """Where nothing is pinned, the question is among the lines."""
        for rows in (20, 9):
            with self.subTest(rows=rows):
                client = build_client()
                with seen(client, rows) as window:
                    await client.on_state(self.state('init'))
                    await client.on_cube_lost()
                    shown = window.lines
                self.assertIn('✕ The cube is gone.', shown)
                for text in ('any key Look for the cube', 'm Go on by hand'):
                    self.assertEqual('\n'.join(shown).count(text), 1)
                self.assertEqual('cube gone' in shown[-1], rows == 20)
                # Given back, only the lines stay
                left = '\n'.join(window.lines)
                self.assertIn('The cube is gone.', left)
                self.assertEqual('Look for the cube' in left, rows == 9)
                self.assertTrue(window.emulator.cursor)

    async def test_window_made_lower(self) -> None:
        """A question waiting is told again where its keys were pinned."""
        look = 'any key Look for the cube'
        for sizes in ((9,), (12, 9), (12, 9, 8), (12, 9, 20, 9)):
            client = build_client()
            with self.subTest(sizes), seen(client, 40) as window:
                await client.on_state(self.state('init'))
                await client.on_cube_lost()
                for rows in sizes:
                    window.emulator.resize(rows, 100)
                    signal.raise_signal(signal.SIGWINCH)
                    await asyncio.sleep(0.01)
                self.assertIn(look, '\n'.join(window.emulator.visible))
                self.assertEqual(
                    '\n'.join(window.lines).count(look),
                    sizes.count(9),
                )
                self.assertNotIn('SOLVE', '\n'.join(window.lines))

    async def test_window_made_lower_while_solving(self) -> None:
        """Only a question is worth a line."""
        client = build_client()
        with seen(client, 40) as window:
            await client.on_state(self.state('stop', 'attempt.stop'))
            window.emulator.resize(9, 100)
            SCREEN.refresh()
            self.assertEqual(window.lines, [])

    async def test_keys_follow_the_state(self) -> None:
        """The former ones leave, a passing state changing nothing."""
        client = build_client()
        client.scramble = {}
        with seen(client) as window, patch.object(client, 'show_scramble'):
            for state, keys in (
                    (self.state(
                        'scrambling', 'attempt.scrambled', 'attempt.skip',
                    ), 'any key Scrambled & start · q Quit'),
                    (self.state('solving', 'attempt.stop'), 'any key Stop'),
                    (self.state('stop'), 'any key Stop'),
            ):
                await client.on_state(state)
                with self.subTest(state=state['state']):
                    self.assertEqual(
                        ' '.join(window.lines[-2].split()),
                        keys.replace(' · ', ' '),
                    )

    async def test_own_console(self) -> None:
        """A screen without a footer pins nothing, nor spells its keys."""
        client = build_client()
        client.screen = SolveScreen(client.options)
        with seen(client) as window:
            client.state, client.waiting = 'init', True
            await client.prompt()
            self.assertIsNone(SCREEN.region)
        self.assertEqual(window.lines, [])

    async def test_time_in_place(self) -> None:
        """The time runs under the steps, and leaves nothing behind."""
        client = build_client()
        with seen(client) as window:
            for time in (5, 6):
                client.screen.steps.append({
                    'name': f'Step { time }', 'index': 0, 'time': time * 10**9,
                    'delta': 0, 'htm': 5, 'ghost': None,
                })
                client.screen.check_and_print_steps(0, 'timer_base')
                client.screen.print_timer(time * 10 ** 9, 'timer_base')
            above = window.lines
            await client.screen.wipe()
            after = window.lines
        self.assertEqual(above[3], '│ Go Go Go: 00:06.000')
        self.assertEqual(
            [line.split()[2] for line in above[1:3]], ['5', '6'],
        )
        self.assertEqual(sum('Go Go Go' in line for line in above), 1)
        self.assertFalse([line for line in after if 'Go Go Go' in line])

    async def test_daemon(self) -> None:
        """A daemon that is old, or gone, is told in the bar too."""
        client = build_client()
        client.launcher = Mock(connect=AsyncMock(), home=client.launcher.home)
        with (
                seen(client) as window,
                patch('term_timer.client.solve.DaemonClient') as daemon,
        ):
            daemon.return_value.outdated = True
            await client.reach()
            self.assertIn('daemon outdated', window.lines[-1])
            daemon.return_value.outdated = False
            await client.reach()
            self.assertNotIn('daemon outdated', window.lines[-1])
            client.stopping = True
            await client.on_gone()
            self.assertIn('daemon gone', window.lines[-1])
        self.assertIn(
            '▲ The daemon runs an older code: term-timer daemon restart',
            window.lines,
        )


class TestConnected(ScreenTestCase):
    """The message welcoming a cube."""

    def test_facts(self) -> None:
        """All that is known is told, a low battery in its colour."""
        cube = CubeReport('GAN12 v1.2', 14, charging=True, gyroscope=True)
        for text in self.draw_all(partial(draw_connected, cube)).values():
            for fact in (
                    '● GAN12 v1.2 connected', 'battery 14%', 'charging',
                    'gyroscope on',
            ):
                self.assertIn(fact, text)
        self.assertEqual(
            plain_connected(cube),
            ['GAN12 v1.2 connected, battery 14%, charging, gyroscope on'],
        )
        self.assertEqual(
            plain_connected(CubeReport('Cube')), ['Cube connected'],
        )


class TestHeldTerminal(unittest.TestCase):
    """The terminal, held for as long as a session runs."""

    def test_windows(self) -> None:
        """Without the signals of a terminal, there is none to watch."""
        terminal = HeldTerminal()
        with patch('term_timer.client.terminal.sys.platform', 'win32'):
            terminal.watch_signals()
            terminal.ignore_signals()
        self.assertEqual(terminal.signal, 0)

    def test_nothing_to_cancel(self) -> None:
        """A signal without a session is only remembered."""
        terminal = HeldTerminal()
        terminal.interrupt(15)
        self.assertEqual(terminal.signal, 15)


if __name__ == '__main__':
    unittest.main()
