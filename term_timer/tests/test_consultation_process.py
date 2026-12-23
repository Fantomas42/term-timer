"""
Tests for the commands that only show, with real processes.

The daemon is missing, late, killed or stopped while it computes: the
command says so or does without, and gives the terminal back.
"""
import json
import os
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import time

from term_timer.tests.terminal import ROOT
from term_timer.tests.test_solve_process import CTRL_C
from term_timer.tests.test_solve_process import OLDER_DAEMON
from term_timer.tests.test_solve_process import ProcessTestCase


class TestConsultation(ProcessTestCase):
    """What becomes of ``stats`` and of the others."""

    def setUp(self) -> None:
        """Write a session, and one whose reading never ends."""
        super().setUp()
        directory = self.home / 'solves'
        directory.mkdir()
        self.stuck = directory / '3x3x3-stuck.json'
        self.solves = json.dumps([
            {'date': rank, 'time': rank * 10**10, 'scramble': 'R U'}
            for rank in range(1, 4)
        ])
        (directory / '3x3x3.json').write_text(self.solves, 'utf-8')
        os.mkfifo(self.stuck)

    def wait_for_question(self) -> int:
        """
        Wait for the daemon to compute.

        Returns:
            The process of the daemon.

        """
        deadline = time.monotonic() + 10
        while True:
            try:
                # Refused as long as nobody reads the other side
                writer = os.open(self.stuck, os.O_WRONLY | os.O_NONBLOCK)
            except OSError:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.01)
            else:
                # Left open, the reader waiting for more
                self.addCleanup(os.close, writer)
                return self.address.pid

    def test_daemon_missing(self) -> None:
        """The daemon is started, once for all the commands."""
        first = self.open_terminal('stats')
        self.assertEqual(first.leave(), 0)
        self.assertIn('all sessions · 3 solves', first.text)
        pid = self.address.pid

        second = self.open_terminal('list')
        self.assertEqual(second.leave(), 0)
        self.assertIn('3 solves · all sessions', second.text)
        self.assertEqual(self.address.pid, pid)

    def test_daemon_killed(self) -> None:
        """The question is asked again to a new daemon."""
        terminal = self.open_terminal('stats', '-u', 'stuck')
        pid = self.wait_for_question()
        self.stuck.unlink()
        self.stuck.write_text(self.solves, 'utf-8')
        os.kill(pid, signal.SIGKILL)

        self.assertEqual(terminal.leave(), 0)
        self.assertIn('session stuck · 3 solves', terminal.text)
        self.assertNotEqual(self.address.pid, pid)

    def test_daemon_stopped(self) -> None:
        """A daemon stopped by someone is not started again."""
        terminal = self.open_terminal('stats', '-u', 'stuck')
        self.wait_for_question()
        self.command('daemon', 'stop')

        self.assertEqual(terminal.leave(), 1)
        self.assertIn('The daemon was stopped', terminal.text)

    def test_interrupted(self) -> None:
        """Ctrl+C leaves at once, and the daemon stays."""
        terminal = self.open_terminal('stats', '-u', 'stuck')
        pid = self.wait_for_question()
        terminal.press(CTRL_C)

        self.assertEqual(terminal.leave(), 0)
        self.assertTrue(terminal.clean)
        self.assertEqual(self.address.pid, pid)

    def test_older_daemon(self) -> None:
        """A daemon on another code answers, and is told about."""
        daemon = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, '-c', OLDER_DAEMON], cwd=ROOT,
            env={**os.environ, 'TERM_TIMER_HOME': str(self.home)},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(daemon.wait)
        self.addCleanup(daemon.send_signal, signal.SIGTERM)
        terminal = self.open_terminal('index')

        self.assertEqual(terminal.leave(), 0)
        self.assertIn('term-timer daemon restart', terminal.text)
        self.assertIn('Sessions 3x3x3', terminal.text)
