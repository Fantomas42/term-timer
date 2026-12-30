"""Tests for what the servers share, whatever the server."""
import ast
import asyncio
import unittest
from http import HTTPStatus
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from typing import Final
from typing import cast
from unittest.mock import AsyncMock
from unittest.mock import Mock
from unittest.mock import patch

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus
from websockets.typing import Origin

from term_timer import hosting
from term_timer.hosting.clients import Client
from term_timer.hosting.server import ServerOptions
from term_timer.hosting.server import SessionServer
from term_timer.hosting.session import HostedSession
from term_timer.hosting.session import Party
from term_timer.protocol.frames import CloseCode
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import ProtocolError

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


class TestSlowClient(unittest.IsolatedAsyncioTestCase):
    """A client that does not read holds nobody back."""

    async def test_goodbye_not_read(self) -> None:
        """Its connection is cut when the goodbye does not go."""
        async def never(*_: object) -> None:
            await asyncio.Event().wait()

        connection = Mock(close=never, send=AsyncMock())
        client = Client(connection, Party('c1', 'slow'), (), 10, '')
        with patch('term_timer.hosting.clients.CLOSE_DELAY', 0.01):
            await client.close(CloseCode.TOO_SLOW)
        self.assertEqual(connection.transport.abort.call_count, 1)
        client.sender.cancel()

    async def test_flush(self) -> None:
        """What is left to send is waited for, for a while only."""
        client = Client(Mock(send=AsyncMock()), Party('c1', 'slow'), (), 9, '')
        client.empty.clear()
        with self.assertLogs('term_timer.hosting.clients', 'WARNING') as log:
            await client.flush(0.01)
        self.assertIn('does not read', log.output[0])
        client.sender.cancel()


class TestHostedSession(unittest.IsolatedAsyncioTestCase):
    """What each kind of session has to say by itself."""

    async def test_to_be_written(self) -> None:
        """Nothing is made up for a kind that forgets a part."""
        session = cast('Any', SimpleNamespace())
        with self.assertRaises(NotImplementedError):
            await HostedSession.draw(session)
        for method, arguments in (
                (HostedSession.load, ()), (HostedSession.keep, (None,)),
                (HostedSession.settle, (None,)), (HostedSession.stats, ()),
                (HostedSession.log_lost, ()),
        ):
            with (
                    self.subTest(method.__name__),
                    self.assertRaises(NotImplementedError),
            ):
                cast('Any', method)(session, *arguments)


class TestSessionServer(unittest.IsolatedAsyncioTestCase):
    """What a server of sessions is before it listens, and as it stops."""

    def setUp(self) -> None:
        """Prepare a server without a door."""
        self.server = cast('Any', SessionServer.__new__(SessionServer))
        self.server.server = None
        self.server.role = 'server'
        self.server.stopping = asyncio.Event()

    async def test_no_door(self) -> None:
        """Without a door there is no port, and nothing to close."""
        self.assertEqual(self.server.port, 0)
        self.server.close_door()
        self.assertTrue(self.server.stopping.is_set())

    async def test_trust_to_be_written(self) -> None:
        """Whom to trust is up to each server."""
        with self.assertRaises(NotImplementedError):
            self.server.trusts(Fields({}))

    async def test_stopping(self) -> None:
        """Nobody comes in nor opens a session once it stops."""
        self.server.refuse_to_stay()
        self.server.stopping.set()
        with self.assertRaises(ProtocolError) as caught:
            self.server.refuse_to_stay()
        self.assertEqual(caught.exception.code, 'busy')
