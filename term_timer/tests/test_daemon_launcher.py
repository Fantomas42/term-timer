"""
Tests for the start and the stop of the daemon, with real processes.

Each one lives in a temporary directory. The systemd ones only check
what is asked to systemctl, which is replaced: the unit itself is tried
by hand, under another name.
"""
import asyncio
import io
import os
import signal
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import AsyncMock
from unittest.mock import Mock
from unittest.mock import patch

from rich.console import Console

from term_timer.client.connection import DaemonClient
from term_timer.client.connection import DaemonGoneError
from term_timer.client.consultation import Consultation
from term_timer.client.consultation import ConsultationError
from term_timer.client.launcher import DaemonLauncher
from term_timer.client.launcher import LaunchError
from term_timer.config import DEFAULT_CONFIG
from term_timer.interface.design.screen import Screen
from term_timer.protocol.discovery import DaemonLock
from term_timer.protocol.discovery import read_address
from term_timer.scripts.commands import daemon as command

ACTION = 'term_timer.scripts.commands.daemon.SCREEN'


class LauncherTestCase(unittest.TestCase):
    """A directory for a daemon, stopped whatever happens."""

    def setUp(self) -> None:
        """Prepare the directory, without any unit for it."""
        # A daemon stopped at once leaves its fork server loading the code,
        # which makes the directories again while they are removed
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / 'home'
        self.home.mkdir()

        patcher = patch.dict(os.environ, {
            'XDG_CONFIG_HOME': str(Path(directory.name) / 'config'),
        })
        patcher.start()
        self.addCleanup(patcher.stop)

        self.launcher = DaemonLauncher(self.home, 'tt-test.service')
        self.addCleanup(self.kill)

    def kill(self) -> None:
        """Kill the daemon of the test, if it is still there."""
        address = read_address(self.home)
        if address is not None and not DaemonLock(self.home).free:
            os.kill(address.pid, signal.SIGKILL)

    def daemon(self, action: str, *, force: bool = False) -> tuple[int, str]:
        """
        Run the command.

        Returns:
            Its exit code, and what it prints.

        """
        output = io.StringIO()
        with patch(ACTION, Screen(Console(file=output))):
            code = command.daemon(
                Namespace(action=action, force=force), self.launcher,
            )

        return code, output.getvalue()


class TestProcess(LauncherTestCase):
    """The daemon as a process of its own."""

    def test_commands(self) -> None:
        """The five commands, one after the other."""
        self.assertEqual(self.daemon('status')[0], command.NOT_RUNNING)
        code, output = self.daemon('stop')
        self.assertEqual(code, 0)
        self.assertIn('No daemon is running', output)
        code, output = self.daemon('reload')
        self.assertEqual(code, 1)

        self.assertIn('Daemon started', self.daemon('start')[1])
        self.assertIn('already', self.daemon('start')[1])
        first = read_address(self.home)

        code, output = self.daemon('status')
        self.assertEqual(code, 0)
        self.assertRegex(output, rf'Pid +{ first and first.pid }\n')
        self.assertRegex(output, r'Run by +a client\n')
        self.assertRegex(output, r'Outdated +no\n')

        self.assertIn('Nothing changed', self.daemon('reload')[1])
        file = self.home / 'config.toml'
        file.write_text(DEFAULT_CONFIG.replace('"cf4op"', '"cfop"'), 'utf-8')
        self.assertIn('cube.method', self.daemon('reload')[1])
        file.write_text('[cube', 'utf-8')
        code, output = self.daemon('reload')
        self.assertEqual(code, 1)
        self.assertIn('config.toml', output)
        file.write_text(DEFAULT_CONFIG, 'utf-8')

        self.assertIn('restarted', self.daemon('restart')[1])
        second = read_address(self.home)
        self.assertNotEqual(first and first.pid, second and second.pid)
        self.assertNotEqual(first and first.token, second and second.token)

        self.assertIn('Daemon stopped', self.daemon('stop')[1])
        self.assertIsNone(read_address(self.home))
        self.assertTrue(DaemonLock(self.home).free)
        self.assertTrue(list((self.home / 'logs').glob('daemon-*.log')))

    def test_busy(self) -> None:
        """A session under way is only ended by force."""
        async def open_session() -> None:
            client = DaemonClient('term', home=self.home)
            await self.launcher.connect(client)
            await client.request('session.open')
            await client.close()

        asyncio.run(open_session())

        for action in ('stop', 'restart'):
            code, output = self.daemon(action)
            self.assertEqual(code, 1)
            self.assertIn('--force', output)
        self.assertRegex(self.daemon('status')[1], r'default +solve')
        self.assertEqual(self.daemon('stop', force=True)[0], 0)

    def test_several_clients_at_once(self) -> None:
        """Clients finding no daemon start a single one."""
        async def scenario() -> set[str]:
            clients = [
                DaemonClient(f'client { index }', home=self.home)
                for index in range(4)
            ]
            await asyncio.gather(*(
                DaemonLauncher(self.home, 'tt-test.service').connect(client)
                for client in clients
            ))
            pids = {
                (await client.request('daemon.status'))['pid']
                for client in clients
            }
            for client in clients:
                await client.close()

            return pids

        self.assertEqual(len(asyncio.run(scenario())), 1)
        self.assertEqual(self.daemon('stop')[0], 0)

    def test_killed(self) -> None:
        """The file a killed daemon leaves behind fools nobody."""
        self.daemon('start')
        address = read_address(self.home)
        assert address is not None  # ruff: ignore[assert]
        os.kill(address.pid, signal.SIGKILL)
        while not DaemonLock(self.home).free:
            pass

        self.assertIsNotNone(read_address(self.home))
        self.assertEqual(self.daemon('status')[0], command.NOT_RUNNING)
        self.assertIn('Daemon started', self.daemon('start')[1])
        self.assertEqual(self.daemon('stop')[0], 0)

    def test_signal(self) -> None:
        """A signal ends the daemon as properly as a command."""
        self.daemon('start')
        address = read_address(self.home)
        assert address is not None  # ruff: ignore[assert]
        os.kill(address.pid, signal.SIGTERM)
        while not DaemonLock(self.home).free:
            pass

        self.assertIsNone(read_address(self.home))

    def test_bad_configuration(self) -> None:
        """A daemon that cannot start says why, at once."""
        file = self.home / 'config.toml'
        for content in ('[cube', '[cube]\nmethod = "magic"\n'):
            file.write_text(content, 'utf-8')

            with self.subTest(content=content):
                code, output = self.daemon('start')
                self.assertEqual(code, 1)
                self.assertIn('The daemon failed', output)


class TestLauncher(LauncherTestCase):
    """What does not need a process."""

    def install(self, home: Path) -> None:
        """Write a unit, as the installer does."""
        path = self.launcher.unit_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f'[Service]\nEnvironment="TERM_TIMER_HOME={ home }"\n', 'utf-8',
        )

    def test_managed(self) -> None:
        """A unit is the one of its directory only."""
        self.assertFalse(self.launcher.managed)
        self.install(self.home / 'other')
        self.assertFalse(self.launcher.managed)
        self.install(self.home)
        self.assertTrue(self.launcher.managed)

    def ask_systemd(
            self, answers: dict[str, list[tuple[int, str]]], error: str,
    ) -> list[str]:
        """
        Start a unit whose daemon never comes.

        Returns:
            What was asked to systemctl.

        """
        self.install(self.home)
        launcher = DaemonLauncher(
            self.home, 'tt-test.service', start_delay=0.5,
        )
        asked = []

        async def systemctl(_: DaemonLauncher, action: str) -> tuple[
                int, str]:
            await asyncio.sleep(0)
            asked.append(action)
            waiting = answers.get(action, [(1, '')])
            return waiting.pop(0) if len(waiting) > 1 else waiting[0]

        with (
                patch.object(DaemonLauncher, 'systemctl', systemctl),
                patch.object(DaemonLauncher, 'spawn') as spawn,
                self.assertRaisesRegex(LaunchError, error),
        ):
            asyncio.run(launcher.start())

        spawn.assert_not_called()

        return asked

    def test_started_by_systemd(self) -> None:
        """
        Once the unit is installed, systemd starts the daemon.

        Asked once, it may do nothing: right after a stop, it has not
        noticed yet that the former daemon left.
        """
        asked = self.ask_systemd({'start': [(0, '')]}, 'journalctl')

        self.assertGreater(asked.count('start'), 1)
        self.assertNotIn('reset-failed', asked)

    def test_unit_failing(self) -> None:
        """A former failure is forgotten, a new one is told at once."""
        asked = self.ask_systemd(
            {'start': [(0, '')], 'is-failed': [(0, ''), (1, ''), (0, '')]},
            'The daemon failed',
        )

        self.assertEqual(asked.count('start'), 2)

    def test_systemd_refuses(self) -> None:
        """What systemd complains about is told."""
        self.ask_systemd({'start': [(5, 'Unit not found.')]}, 'not found')

    def test_systemctl(self) -> None:
        """The code and the complaint of systemctl are read."""
        process = AsyncMock(returncode=5)
        process.communicate.return_value = (b'', b'Unit not found.\n')
        with patch(
                'asyncio.create_subprocess_exec',
                AsyncMock(return_value=process),
        ) as execute:
            self.assertEqual(
                asyncio.run(self.launcher.systemctl('start')),
                (5, 'Unit not found.'),
            )
        self.assertEqual(
            execute.call_args.args,
            ('systemctl', '--user', 'start', 'tt-test.service'),
        )

    def test_stuck(self) -> None:
        """A daemon holding its directory and saying nothing is told."""
        lock = DaemonLock(self.home)
        lock.acquire()
        self.addCleanup(lock.release)
        launcher = DaemonLauncher(
            self.home, 'tt-test.service', start_delay=0.05,
        )

        with self.assertRaisesRegex(LaunchError, 'does not answer'):
            asyncio.run(launcher.start())
        with self.assertRaisesRegex(LaunchError, 'does not answer'):
            asyncio.run(launcher.stop())

    def test_configuration(self) -> None:
        """The daemon reads the same configuration, wherever it starts."""
        for configured, expected in (
                ('', None), ('here.toml', str(Path.cwd() / 'here.toml')),
        ):
            with (
                    self.subTest(configured=configured),
                    patch.dict(os.environ),
                    patch(
                        'term_timer.client.launcher.CONFIG_FILE_ENV',
                        configured,
                    ),
            ):
                os.environ.pop('TERM_TIMER_CONFIG', None)
                self.assertEqual(
                    self.launcher.environment.get('TERM_TIMER_CONFIG'),
                    expected,
                )

    def test_never_leaving(self) -> None:
        """A daemon which stops answering without leaving is told."""
        lock = DaemonLock(self.home)
        lock.acquire()
        self.addCleanup(lock.release)
        launcher = DaemonLauncher(
            self.home, 'tt-test.service', stop_delay=0.05,
        )
        with (
                patch(
                    'term_timer.client.launcher.DaemonClient',
                    return_value=AsyncMock(),
                ),
                self.assertRaisesRegex(LaunchError, 'does not leave'),
        ):
            asyncio.run(launcher.stop())

    def test_restart_command(self) -> None:
        """The command tells whether there was a daemon to restart."""
        for there, said in (
                (True, 'Daemon restarted.'),
                (False, 'No daemon was running, started one.'),
        ):
            with (
                    self.subTest(there=there),
                    patch.object(
                        DaemonLauncher, 'restart',
                        AsyncMock(return_value=there),
                    ),
            ):
                code, output = self.daemon('restart')
                self.assertEqual(code, 0)
                self.assertIn(said, output)

    def test_consultation(self) -> None:
        """A question without a daemon to answer says why."""
        consultation = Consultation('test', self.launcher)
        with (
                patch.object(
                    DaemonLauncher, 'connect',
                    AsyncMock(side_effect=LaunchError('It does not start')),
                ),
                self.assertRaisesRegex(ConsultationError, 'not start'),
        ):
            asyncio.run(consultation.reach())

    def test_consultation_lost_twice(self) -> None:
        """A daemon dying twice on a question is not asked any more."""
        async def scenario() -> None:
            consultation = Consultation('test', self.launcher)
            consultation.daemon = Mock(
                request=AsyncMock(side_effect=DaemonGoneError('Gone')),
            )
            with self.assertRaisesRegex(ConsultationError, 'Gone'):
                await consultation.ask('solves.list', again=True)

        asyncio.run(scenario())
