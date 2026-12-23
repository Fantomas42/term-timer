"""Tests for the client of a training, without a daemon nor a terminal."""
import json
import unittest
from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import patch

from term_timer.arguments import get_arguments
from term_timer.client.keyboard import Key
from term_timer.client.request import training_request
from term_timer.client.train import TrainClient
from term_timer.interface.console import console


def build_client(*arguments: str) -> TrainClient:
    """
    Build a client whose daemon says yes to everything.

    Returns:
        The client.

    """
    with patch('sys.argv', ['term-timer', 'train', '-s', 'oll', *arguments]):
        options = get_arguments()
    client = TrainClient(options, training_request(options))
    client.sid = 's1'
    client.daemon.request = AsyncMock(  # type: ignore[method-assign]
        return_value={},
    )

    return client


class TestTrainClient(unittest.IsolatedAsyncioTestCase):
    """What a training adds to a solve."""

    async def test_keys_of_a_rating(self) -> None:
        """They are ones only when the attempt takes a rating."""
        for ratings, char, added in (
                ([1, 2, 3, 4], '3', {'rating': 3}),
                ([1, 2, 3, 4], ' ', {}),
                ([1, 2, 3, 4], 'z', {}),
                ([], '3', {}),
        ):
            with self.subTest(ratings=ratings, char=char):
                client = build_client()
                client.state = 'saving'
                client.ratings = ratings
                client.accepts = {
                    'attempt.settle': ['save', 'discard', 'retry'],
                }
                await client.on_key(Key(char, 10))
                client.daemon.request.assert_awaited_once_with(  # type: ignore[attr-defined]
                    'attempt.settle', sid='s1', then='next',
                    verdict='discard' if char == 'z' else 'save', **added,
                )

    def test_request(self) -> None:
        """Every option of the command line goes through the wire."""
        for arguments, name, value in (
                (('-c', '27', '21'), 'cases', ['27', '21']),
                (('-i', 'Dot'), 'filter', ['Dot']),
                (('-e', 'new', 'review'), 'state', ['new', 'review']),
                (('-d',), 'oldest', 5), (('-t', '3'), 'slowest', 3),
                (('-n',), 'random', -1), (('-m', '0'), 'new_cases', 0),
                (('-r', 'a'), 'seed', 'a'), (('7',), 'solves', 7),
                (('-f',), 'free_play', True), (('-o', 'UF'), 'orientation',
                                               'UF'),
        ):
            with self.subTest(arguments):
                request = build_client(*arguments).request
                self.assertEqual(request[name], value)
                self.assertEqual(json.loads(json.dumps(request)), request)

    def test_session_of_another_command(self) -> None:
        """A training is taken back by the very same command line."""
        client = build_client('-m', '0')
        client.sid = ''
        info: dict[str, Any] = {
            'kind': 'train', 'cube_size': 3, 'free_play': False,
            'pilot': None,
            'options': {
                name: client.request[name] for name in (
                    'solves', 'orientation', 'step', 'new_cases', 'fsrs',
                    'rating',
                )
            },
        }
        snapshot = {'session.info': info}
        self.assertTrue(client.is_ours({'sid': 's1', 'snapshot': snapshot}))
        info['options']['step'] = 'pll'
        self.assertFalse(client.is_ours({'sid': 's1', 'snapshot': snapshot}))

    async def test_state_pool_drained(self) -> None:
        """A session without any case left says why it ends."""
        client = build_client('-e', 'new')
        with console.capture() as capture:
            await client.on_end({'reason': 'completed'})
        self.assertIn(
            'No case left in state "new" for CFOP/OLL', capture.get(),
        )
        self.assertEqual(client.code, 0)

    def test_failure_not_rated(self) -> None:
        """Only what should be in the file is missing from it."""
        client = build_client()
        client.pending_saved = False
        for failed, rating, lacking in (
                (True, {}, False), (True, {'name': 'Again'}, True),
                (False, {}, True),
        ):
            with self.subTest(failed=failed, rating=rating):
                client.screen.failed = failed
                client.screen.rating = rating
                self.assertIs(client.lacking, lacking)


if __name__ == '__main__':
    unittest.main()
