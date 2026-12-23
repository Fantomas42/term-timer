"""
Tests for the commands and the pages that write, with real processes.

The daemon is missing, older, stuck or killed in the middle, the
directory refuses the writes, two terminals change the same solve: no
solve is lost, and what is said is what happened.
"""
import json
import os
import signal
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from pathlib import Path
from typing import Any
from typing import Final

from term_timer.tests.terminal import PROGRAM
from term_timer.tests.terminal import ROOT
from term_timer.tests.test_solve_process import CTRL_C
from term_timer.tests.test_solve_process import SolveTestCase

COUNT: Final = 5

# A daemon that never comes back from its write, the new content being
# on the disk and the file not replaced yet
STUCK_DAEMON: Final = """
import sys, time
from pathlib import Path
from term_timer import in_out
from term_timer.daemon import __main__ as daemon

def stuck(self, target):
    if self.suffix == '.tmp' and target.name.startswith('3x3x3'):
        (Path(sys.argv[1]) / 'stuck').touch()
        time.sleep(60)
    return replace(self, target)

replace, Path.replace = Path.replace, stuck
sys.exit(daemon.main())
"""

# A daemon from before the writings
OLDER_DAEMON: Final = """
import sys
from term_timer.daemon import __main__ as daemon
from term_timer.daemon.server import Daemon

start = Daemon.start

async def older(self):
    self.build = 'older'
    del self.commands['solves.edit'], self.commands['solves.delete']
    await start(self)

Daemon.start = older
sys.exit(daemon.main())
"""

SERVER: Final = """
import sys
from term_timer.server import app

app.webbrowser.open = lambda url: None
app.Server().run_server('127.0.0.1', int(sys.argv[1]), debug=False)
"""

# Sends a form, and prints why it is refused
BROWSER: Final = """
import sys, urllib.error, urllib.request

try:
    urllib.request.urlopen(sys.argv[1], sys.argv[2].encode())
except urllib.error.HTTPError as error:
    print(error.code, error.read().decode())
"""


class WritingTestCase(SolveTestCase):
    """A home with a session of solves timed by hand."""

    def setUp(self) -> None:
        """Write the session."""
        super().setUp()
        self.directory = self.home / 'solves'
        self.directory.mkdir()
        self.path = self.directory / '3x3x3.json'
        self.path.write_text(json.dumps([
            {'date': rank * 100, 'time': rank * 10**10, 'scramble': 'R U'}
            for rank in range(1, COUNT + 1)
        ], indent=1), 'utf-8')
        self.before = self.path.read_text('utf-8')

    @property
    def dates(self) -> list[int]:
        """Dates of the solves written."""
        return [solve['date'] for solve in self.solves()]

    def environment(self) -> dict[str, str]:
        """
        Tell a process where to live.

        Returns:
            Its environment.

        """
        return {
            **os.environ,
            'TERM_TIMER_HOME': str(self.home),
            'TERM_TIMER_NO_BANNER': '1',
            'TERM_TIMER_DEBUG': '0',
            'TERM_TIMER_UNIT': 'term-timer-test.service',
            'XDG_CONFIG_HOME': str(self.home),
        }

    def start_daemon(self, code: str) -> 'subprocess.Popen[bytes]':
        """
        Start a daemon that is not quite the real one.

        Returns:
            Its process.

        """
        daemon = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, '-c', code, str(self.home)], cwd=ROOT,
            env=self.environment(), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(daemon.wait)
        self.addCleanup(daemon.kill)
        self.wait_for(self.home / 'daemon.json')

        return daemon

    def wait_for(self, path: Path) -> None:
        """Wait for a file to be there."""
        deadline = time.monotonic() + 10
        while not path.exists():
            self.assertLess(time.monotonic(), deadline, path)
            time.sleep(0.01)

    def run_command(
            self, *arguments: str,
    ) -> 'subprocess.CompletedProcess[str]':
        """
        Run a command, its outputs apart.

        Returns:
            What it did.

        """
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, *PROGRAM, *arguments], cwd=ROOT,
            env=self.environment(), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=30, check=False,
        )


class TestCommands(WritingTestCase):
    """What becomes of ``edit``, ``delete``, ``import`` and ``merge``."""

    def test_delete(self) -> None:
        """The solve is shown, the question asked, and it goes."""
        terminal = self.open_terminal('delete', '2')
        terminal.wait('permanently delete this solve ? (y/N)')
        self.assertEqual(self.path.read_text('utf-8'), self.before)
        terminal.press('y\n')

        self.assertEqual(terminal.leave(), 0)
        self.assertIn('Solve #2 deleted', terminal.text)
        self.assertEqual(self.dates, [100, 300, 400, 500])

    def test_two_terminals(self) -> None:
        """Asked twice, one solve goes and the other terminal says so."""
        first = self.open_terminal('delete', '2')
        first.wait('(y/N)')
        second = self.open_terminal('delete', '2')
        second.wait('(y/N)')
        first.press('y\n')
        self.assertEqual(first.leave(), 0)
        second.press('y\n')

        self.assertEqual(second.leave(), 1)
        self.assertIn('nothing was written', second.text)
        self.assertEqual(self.dates, [100, 300, 400, 500])

    def test_daemon_gone_during_the_question(self) -> None:
        """Another daemon writes when the first one left meanwhile."""
        terminal = self.open_terminal('delete', '2')
        terminal.wait('(y/N)')
        os.kill(self.address.pid, signal.SIGKILL)
        terminal.press('y\n')

        self.assertEqual(terminal.leave(), 0)
        self.assertEqual(self.dates, [100, 300, 400, 500])

    def test_interrupted(self) -> None:
        """Ctrl+C at the question leaves everything as it is."""
        for arguments in (('delete', '2'), ('edit', '2', '-f', 'DNF')):
            with self.subTest(arguments=arguments):
                terminal = self.open_terminal(*arguments)
                terminal.wait('(y/N)')
                terminal.press(CTRL_C)

                self.assertEqual(terminal.leave(), 0)
                self.assertTrue(terminal.clean)
                self.assertEqual(self.path.read_text('utf-8'), self.before)

    def test_daemon_killed_while_writing(self) -> None:
        """The file is the former one, and nothing is claimed."""
        for arguments in (('delete', '2'), ('edit', '2', '-f', 'DNF')):
            with self.subTest(arguments=arguments):
                daemon = self.start_daemon(STUCK_DAEMON)
                terminal = self.open_terminal(*arguments)
                terminal.wait('(y/N)')
                terminal.press('y\n')
                self.wait_for(self.home / 'stuck')
                daemon.kill()
                daemon.wait()

                self.assertEqual(terminal.leave(), 1)
                self.assertIn('left before answering', terminal.text)
                self.assertNotIn('updated', terminal.text)
                self.assertNotIn('Solve #2 deleted', terminal.text)
                self.assertEqual(self.path.read_text('utf-8'), self.before)
                (self.home / 'stuck').unlink()
                (self.home / 'daemon.json').unlink()

        # What is left of the write bothers nobody
        self.assertEqual(self.run_command('edit', '2', '-f', 'DNF', '-y')
                         .returncode, 0)
        self.assertEqual(self.flags, ['', 'DNF', '', '', ''])

    def test_client_killed(self) -> None:
        """A write under way ends without its client."""
        self.start_daemon(
            STUCK_DAEMON.replace('time.sleep(60)', 'time.sleep(1)'),
        )
        terminal = self.open_terminal('edit', '2', '-f', 'DNF', '-y')
        self.wait_for(self.home / 'stuck')
        terminal.process.kill()

        deadline = time.monotonic() + 10
        while self.flags[1] != 'DNF':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        self.assertEqual(len(self.solves()), COUNT)

    def test_older_daemon(self) -> None:
        """A daemon on another code writes nothing, and is told about."""
        self.start_daemon(OLDER_DAEMON)
        result = self.run_command('edit', '2', '-f', 'DNF', '-y')

        self.assertEqual(result.returncode, 1)
        for output in (result.stdout, result.stderr):
            self.assertEqual(output.count('term-timer daemon restart'), 1)
        self.assertNotIn('updated', result.stdout)
        self.assertEqual(self.path.read_text('utf-8'), self.before)

    def test_directory_not_writable(self) -> None:
        """The reason is told, and the file intact."""
        self.run_command('index')
        self.directory.chmod(0o555)
        self.addCleanup(self.directory.chmod, 0o755)
        result = self.run_command('edit', '1', '2', '-m', 'x', '-y')

        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count('cannot be written'), 2)
        self.assertNotIn('updated', result.stdout)
        self.assertEqual(self.path.read_text('utf-8'), self.before)

    def test_unreadable_file(self) -> None:
        """A damaged session is neither shown nor written."""
        self.path.write_text(self.before[:-10], 'utf-8')
        result = self.run_command('edit', '1', '-m', 'x', '-y')

        self.assertEqual(result.returncode, 1)
        self.assertIn('3x3x3.json cannot be read', result.stdout)
        self.assertEqual(self.path.read_text('utf-8'), self.before[:-10])

    def test_import_and_merge(self) -> None:
        """Only solves go to the output, whatever else there is to say."""
        export = self.home / 'export.csv'
        export.write_text(
            'No.;Time;Comment;Scramble;Date;P.1\n'
            '1;12.34;;R U F;2026-11-20 10:00:00;12.34\n', 'utf-8',
        )
        self.start_daemon(OLDER_DAEMON)
        imported = self.run_command('import', str(export))
        merged = self.run_command('merge', str(self.path), str(self.path))

        for result in (imported, merged):
            self.assertEqual(result.returncode, 0)
            self.assertIn('term-timer daemon restart', result.stderr)
        self.assertEqual(json.loads(imported.stdout)[0]['time'], 12_340_000_000)
        self.assertEqual(merged.stdout, f'{ self.before }\n')

        missing = self.run_command('import', str(self.home / 'none.csv'))
        self.assertEqual((missing.returncode, missing.stdout), (1, ''))
        self.assertIn('none.csv', missing.stderr)
        self.assertEqual(self.path.read_text('utf-8'), self.before)

    def test_daemon_killed_while_converting(self) -> None:
        """The files are read again by another daemon."""
        export = (
            'No.;Time;Comment;Scramble;Date;P.1\n'
            '1;12.34;;R U F;2026-11-20 10:00:00;12.34\n'
        )
        for command, name, content, count in (
                ('import', 'stuck.csv', export, 1),
                ('merge', 'stuck.json', self.before, COUNT),
        ):
            with self.subTest(command=command):
                self.run_command('index')
                fifo = self.home / name
                os.mkfifo(fifo)
                terminal = self.open_terminal(command, str(fifo))
                # Opens once the daemon reads the other side
                with fifo.open('w', encoding='utf-8'):
                    fifo.unlink()
                    fifo.write_text(content, 'utf-8')
                    os.kill(self.address.pid, signal.SIGKILL)

                    self.assertEqual(terminal.leave(), 0)
                self.assertEqual(len(json.loads(terminal.text)), count)
                self.assertEqual(self.path.read_text('utf-8'), self.before)

    def test_interrupted_while_converting(self) -> None:
        """Ctrl+C gives the conversion up, the daemon staying."""
        self.run_command('index')
        for command, name in (
                ('import', 'stuck.csv'), ('merge', 'stuck.json'),
        ):
            with self.subTest(command=command):
                fifo = self.home / name
                os.mkfifo(fifo)
                terminal = self.open_terminal(command, str(fifo))
                with fifo.open('w', encoding='utf-8'):
                    terminal.press(CTRL_C)
                    terminal.leave()

                self.assertTrue(terminal.clean)
                self.assertNotIn('Traceback', terminal.text)
                self.assertEqual(self.run_command('index').returncode, 0)
                self.assertEqual(self.path.read_text('utf-8'), self.before)


class TestServer(WritingTestCase):
    """What the pages change, through a server of their own."""

    def setUp(self) -> None:
        """Start the server, and no daemon."""
        super().setUp()
        with socket.create_server(('127.0.0.1', 0)) as free:
            port = free.getsockname()[1]
        self.url = f'http://127.0.0.1:{ port }'
        server = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, '-c', SERVER, str(port)], cwd=ROOT,
            env=self.environment(), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        deadline = time.monotonic() + 15
        while True:
            try:
                self.ask('/')
                break
            except urllib.error.URLError:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)

    def ask(self, path: str, **form: Any) -> tuple[int, str]:  # ruff: ignore[any-type]
        """
        Ask for a page, or send a form.

        Returns:
            Its status and its body, redirections followed.

        """
        data = urllib.parse.urlencode(form).encode() if form else None
        try:
            with urllib.request.urlopen(  # ruff: ignore[suspicious-url-open-usage]
                    f'{ self.url }{ path }', data, timeout=30,
            ) as answer:
                return answer.status, answer.read().decode()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read().decode()

    def test_daemon_started(self) -> None:
        """Reading needs no daemon, the first change starts one."""
        self.assertEqual(self.ask('/3/default/2/')[0], HTTPStatus.OK)
        self.assertFalse((self.home / 'daemon.json').exists())

        status, body = self.ask(
            '/3/default/2/comment/', date=200, comment='from a page',
        )
        self.assertEqual(status, HTTPStatus.OK)
        self.assertIn('from a page', body)
        self.assertEqual(self.solves()[1]['comment'], 'from a page')

        # The token stays between the server and the daemon
        for path in ('/', '/3/default/', '/3/default/2/'):
            self.assertNotIn(self.address.token, self.ask(path)[1])

        self.assertEqual(
            self.ask('/3/default/2/delete/', date=200)[0], HTTPStatus.OK,
        )
        status, body = self.ask('/3/default/2/delete/', date=200)
        self.assertEqual(status, HTTPStatus.CONFLICT)
        self.assertIn('This solve moved', body)
        self.assertNotIn(self.address.token, body)
        self.assertEqual(self.dates, [100, 300, 400, 500])

    def test_daemon_killed_while_writing(self) -> None:
        """The page says so, the file is intact and the site stays."""
        daemon = self.start_daemon(STUCK_DAEMON)
        form = urllib.parse.urlencode({'date': 200, 'flag': 'DNF'}).encode()
        page = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            [
                sys.executable, '-c', BROWSER,
                f'{ self.url }/3/default/2/flag/', form.decode(),
            ],
            stdout=subprocess.PIPE, text=True,
        )
        self.wait_for(self.home / 'stuck')
        daemon.kill()
        output = page.communicate(timeout=30)[0]

        self.assertTrue(output.startswith('503 '), output[:80])
        self.assertIn('left before answering', output)
        self.assertEqual(self.path.read_text('utf-8'), self.before)
        self.assertEqual(self.ask('/3/default/2/')[0], HTTPStatus.OK)

    def test_older_daemon(self) -> None:
        """A daemon on another code: the page says what to do."""
        self.start_daemon(OLDER_DAEMON)
        status, body = self.ask('/3/default/2/delete/', date=200)

        self.assertEqual(status, HTTPStatus.SERVICE_UNAVAILABLE)
        self.assertIn('term-timer daemon restart', body)
        self.assertEqual(self.path.read_text('utf-8'), self.before)
        self.assertEqual(self.ask('/3/default/')[0], HTTPStatus.OK)
