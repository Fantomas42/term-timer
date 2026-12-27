"""Tests for what the servers share, whatever the server."""
import ast
import asyncio
import unittest
from http import HTTPStatus
from pathlib import Path
from typing import Final

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus
from websockets.typing import Origin

from term_timer import hosting
from term_timer.hosting.server import ServerOptions
from term_timer.hosting.server import SessionServer

ROOT: Final = Path(str(hosting.__file__)).parent


class TestHosting(unittest.TestCase):
    """What hosts a session knows nothing of the server doing it."""

    def test_no_daemon(self) -> None:
        """Nothing of a server is needed, nor of its files."""
        paths = sorted(ROOT.glob('*.py'))
        self.assertIn(ROOT / 'server.py', paths)

        for path in paths:
            with self.subTest(path.name):
                modules = {
                    node.module or ''
                    for node in ast.walk(ast.parse(path.read_text('utf-8')))
                    if isinstance(node, ast.ImportFrom)
                }
                self.assertFalse([
                    module for module in modules
                    if module.startswith(
                        ('term_timer.daemon', 'term_timer.arena'),
                    )
                ])

    def test_no_page(self) -> None:
        """A server that names no web page lets none in."""
        async def scenario() -> None:
            server = SessionServer(ServerOptions())
            await server.listen('127.0.0.1')
            try:
                with self.assertRaises(InvalidStatus) as caught:
                    await connect(
                        f'ws://127.0.0.1:{ server.port }',
                        origin=Origin('https://example.com'),
                    )
                self.assertEqual(
                    caught.exception.response.status_code,
                    HTTPStatus.FORBIDDEN,
                )
            finally:
                server.close_door()
                await server.see_off()

        asyncio.run(scenario())
