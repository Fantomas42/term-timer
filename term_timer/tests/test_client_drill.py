"""Tests for the client of a drill, without a daemon nor a terminal."""
import json
import unittest
from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import patch

from term_timer.arguments import get_arguments
from term_timer.client import drill as drill_module
from term_timer.client.drill import DrillClient
from term_timer.client.request import drill_request
from term_timer.interface.design.screen import SCREEN

REPS = [
    {'algorithm': 'R U', 'htm': 2, 'time': time, 'tps': 2.5, 'fluency': 0,
     'counter': counter}
    for counter, time in enumerate((800_000_000, 700_000_000), 1)
]


def build_client(*arguments: str, algorithm: str = 'R U') -> DrillClient:
    """
    Build a client whose daemon says yes to everything.

    Returns:
        The client, in a session.

    """
    # Never on the cube of whoever runs the tests
    with patch('sys.argv', [
            'term-timer', 'drill', algorithm, '-b', 'off', *arguments,
    ]):
        options = get_arguments()
    client = DrillClient(options, drill_request(options))
    client.sid = 's1'
    client.daemon.request = AsyncMock(  # type: ignore[method-assign]
        return_value={},
    )
    info = {
        'kind': 'drill', 'cube_size': 3, 'free_play': False, 'pilot': None,
        'source': None,
        'drill': {'algorithm': 'R U', 'htm': 2, 'qtm': 2},
        'options': {
            name: value for name, value in client.request.items()
            if name in {'solves', 'countdown', 'orientation', 'algorithm'}
        },
    }
    client.info = info
    client.snapshot = {'session.info': info}

    return client


class TestDrillClient(unittest.IsolatedAsyncioTestCase):
    """What a drill adds to a solve, and what it leaves out."""

    def test_request(self) -> None:
        """Every option of the command line goes through the wire."""
        for arguments, name, value in (
                ((), 'algorithm', 'R U'), (('-t', '5'), 'solves', 5),
                (('-d', '30'), 'duration', 30), (('-i', '3'), 'countdown', 3),
                (('-o', 'UF'), 'orientation', 'UF'),
        ):
            with self.subTest(arguments):
                request = build_client(*arguments).request
                self.assertEqual(request[name], value)
                self.assertEqual(json.loads(json.dumps(request)), request)

    def test_session_of_another_command(self) -> None:
        """A drill is taken back by the very same command line."""
        client = build_client()
        client.sid = ''
        session: dict[str, Any] = {'sid': 's1', 'snapshot': client.snapshot}
        self.assertTrue(client.is_ours(session))
        client.request['algorithm'] = 'R F'
        self.assertFalse(client.is_ours(session))

    async def test_header(self) -> None:
        """The algorithm is shown with its limits, here by hand."""
        for arguments, reps, limit in (
                ((), 'no limit', 'none'), (('-t', '3'), '3', 'none'),
                (('-t', '3', '-d', '90'), '3', '1:30'),
        ):
            with self.subTest(arguments):
                client = build_client(*arguments)
                with SCREEN.console.capture() as capture:
                    self.assertTrue(client.announce())
                    await client.connect_cube()
                self.assertEqual(capture.get().splitlines(), [
                    '# drill, R U, 2 HTM',
                    f'Reps        { reps }', f'Time limit  { limit }',
                ])

    async def test_reps(self) -> None:
        """The titles are written once, a wrong move under the reps."""
        client = build_client()
        with SCREEN.console.capture() as capture:
            for rep, delta in zip(REPS, (None, -100_000_000), strict=True):
                client.stats = {'delta': delta}
                await client.on_drill(rep)
            await client.on_cancel({
                'reason': 'bad_move', 'move': "F'", 'expected': 'U2',
            })
        self.assertEqual(capture.get().splitlines(), [
            '',
            '  Rep       Time    Delta    TPS  Fluency',
            ' #001  00:00.800        -   2.50        -',
            ' #002  00:00.700    -0.10   2.50        -',
            "Bad move: F' expected U2",
        ])
        self.assertEqual((client.attempts, client.screen.first), (
            2, 800_000_000,
        ))

    def test_time_left(self) -> None:
        """A daemon lost does not give the time already spent back."""
        client = build_client('-t', '5', '-d', '60')
        client.attempts = 2
        with patch.object(drill_module, 'time') as clock:
            clock.monotonic.return_value = 100
            client.announce()
            clock.monotonic.return_value = 145
            request = client.remaining
            if request is None:
                self.fail('Nothing left')
            self.assertEqual((request['solves'], request['duration']), (3, 15))
            clock.monotonic.return_value = 160
            self.assertIsNone(client.remaining)

    async def test_summary(self) -> None:
        """It takes two reps, and a routine asking for it."""
        for reps, chained, show_stats, shown in (
                (2, False, False, True), (1, False, False, False),
                (0, False, False, False),
                (2, True, False, False), (2, True, True, True),
        ):
            with self.subTest(reps=reps, chained=chained, stats=show_stats):
                client = build_client()
                client.reps = REPS[:reps]
                client.chained = chained
                client.options.show_stats = show_stats
                with SCREEN.console.capture() as capture:
                    await client.summarize()
                self.assertIs('# drill, R U, summary' in capture.get(), shown)


if __name__ == '__main__':
    unittest.main()
