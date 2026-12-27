"""Tests for the arena and its bots, in processes of their own."""
import json
import os
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from typing import Final

from term_timer.client.arena import ArenaClient
from term_timer.protocol.identity import Identity
from term_timer.protocol.invitation import Invitation

LOCALHOST: Final = '127.0.0.1'

# Whatever is waited for, a test never hangs longer
PATIENCE: Final = 20.0

# What importing term-timer makes in a home, an arena adding nothing
MADE: Final = frozenset({
    'config.toml', 'logs', 'routines', 'solves', 'trainings',
})


class TestArenaProcess(unittest.IsolatedAsyncioTestCase):
    """The programs a battle is made of."""

    def setUp(self) -> None:
        """Prepare a home nobody uses."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)

    def launch(self, *arguments: str) -> subprocess.Popen[str]:
        """
        Start a program.

        Returns:
            Its process, killed at the end of the test.

        """
        process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
            [sys.executable, '-m', *arguments],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env={**os.environ, 'TERM_TIMER_HOME': str(self.home)},
        )
        guard = threading.Timer(PATIENCE, process.kill)
        guard.start()

        def end() -> None:
            guard.cancel()
            process.kill()
            process.communicate()

        self.addCleanup(end)

        return process

    def arena(self) -> tuple[subprocess.Popen[str], dict[str, Any]]:
        """
        Start an arena.

        Returns:
            Its process, and where it says it is.

        """
        process = self.launch(
            'term_timer.arena', '--host', LOCALHOST,
            '--address', LOCALHOST, '--port', '0',
        )
        if process.stdout is None:
            self.fail('No output')

        return process, json.loads(process.stdout.readline())

    @staticmethod
    def host(address: dict[str, Any]) -> ArenaClient:
        """
        Prepare the client of the host.

        Returns:
            The client, not connected yet.

        """
        return ArenaClient(
            'test',
            Invitation(LOCALHOST, address['port'], '', address['fingerprint']),
            Identity.generate(), player='Host', token=address['token'],
        )

    async def test_battle(self) -> None:
        """Bots play, then the arena is told to stop, and all end well."""
        process, address = self.arena()
        async with self.host(address) as host:
            opened = await host.request(
                'room.open', role='spectator',
                rules={'matches': 1, 'countdown': 3},
            )
            bots = [
                self.launch(
                    'term_timer.arena.bot', opened['invitation'],
                    '--time', seconds, '--spread', '0',
                )
                for seconds in ('0.3', '0.4')
            ]
            result = await host.wait_for('room.result')
            self.assertEqual(
                [line['name'] for line in result['standings']],
                ['Bot 0.3', 'Bot 0.4'],
            )
            process.send_signal(signal.SIGTERM)
            while await host.events.get() is not None:
                continue
            self.assertEqual(host.opened.close_code, 4410)

        for program in (process, *bots):
            _, errors = program.communicate(timeout=PATIENCE)
            self.assertEqual(program.returncode, 0, errors)
            self.assertNotIn('Traceback', errors)
            self.assertNotIn(address['token'], errors)
        self.assertEqual({path.name for path in self.home.iterdir()}, MADE)
        self.assertEqual([*(self.home / 'solves').rglob('*.json')], [])

    async def test_arena_killed(self) -> None:
        """A bot whose arena dies ends by itself."""
        process, address = self.arena()
        async with self.host(address) as host:
            opened = await host.request('room.open')
            bot = self.launch('term_timer.arena.bot', opened['invitation'])
            state = await host.wait_for('room.state')
            while len(state['players']) < 2:
                state = await host.wait_for('room.state')
            process.kill()
            while await host.events.get() is not None:
                continue
        bot.communicate(timeout=PATIENCE)
        self.assertIsNotNone(bot.returncode)
        self.assertGreaterEqual(bot.returncode, 0)

    async def test_bot_refused(self) -> None:
        """A bot says why it cannot play."""
        for link, message in (
                ('nowhere', 'Not an invitation'),
                (
                    f'tt-arena://{ LOCALHOST }:1/K7QM?fp={ "0" * 32 }',
                    'No arena at',
                ),
        ):
            with self.subTest(link=link):
                bot = self.launch('term_timer.arena.bot', link)
                _, errors = bot.communicate(timeout=PATIENCE)
                self.assertEqual(bot.returncode, 1)
                self.assertIn(message, errors)
                self.assertNotIn('Traceback', errors)
