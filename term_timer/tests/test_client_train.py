"""Tests for the client of a training, without a daemon nor a terminal."""
import json
import unittest
from datetime import timedelta
from typing import Any
from typing import Final
from unittest.mock import AsyncMock
from unittest.mock import patch

from cubing_algs.vcube import VCube
from fsrs import State

from term_timer.arguments import get_arguments
from term_timer.client.connection import DaemonGoneError
from term_timer.client.keyboard import Key
from term_timer.client.request import training_request
from term_timer.client.train import TrainClient
from term_timer.constants import DNF
from term_timer.constants import SECOND
from term_timer.constants import SolveFlag
from term_timer.interface.design.screen import SCREEN
from term_timer.interface.design.theme import current_theme
from term_timer.solve import Solve
from term_timer.tests.trainings import make_card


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


def scramble(attempt: int) -> dict[str, Any]:
    """
    Tell a case, as the daemon does.

    Returns:
        The scramble.

    """
    return {
        'case': {'code': '27', 'solution': 'R', 'attempt': attempt},
        'card': None, 'index': 1, 'scramble': 'R', 'oriented': 'R',
        'facelets': VCube().state,
    }


def solve(seconds: float, flag: SolveFlag = '') -> Solve:
    """
    Make an attempt by hand.

    Returns:
        The attempt.

    """
    return Solve(1, int(seconds * SECOND), 'R', flag=flag)


STATS: Final[dict[str, Any]] = {
    'delta': -SECOND, 'trend': '', 'peak_ratio': None, 'projections': [],
    'series': [{'kind': 'ao', 'size': 5, 'value': 2 * SECOND}],
}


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
        with SCREEN.console.capture() as capture:
            await client.on_end({'reason': 'completed'})
        self.assertIn(
            'No case left in state "new" for CFOP/OLL.', capture.get(),
        )
        self.assertEqual(client.code, 0)

    async def test_settled_at_its_stop(self) -> None:
        """An attempt nothing is asked about is shown, and counted."""
        client = build_client()
        client.state = 'scrambling'
        with patch.object(client, 'show_result', AsyncMock()) as show:
            await client.on_train({'rating': '', 'card': None})
            show.assert_not_called()
            self.assertEqual((client.attempts, client.solves), (1, []))

            self.trainings(client, [1000])
            await client.on_scramble(scramble(3))
            client.pending = solve(1.5)
            await client.on_train({'rating': '', 'card': None})
            show.assert_awaited_once_with()
        self.assertEqual(client.attempts, 2)
        self.assertEqual(len(client.trained), 1)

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

    async def test_times_before_an_attempt(self) -> None:
        """They follow what is kept, and only that."""
        client = build_client()
        self.trainings(client, [1000, 2000])
        await client.learn()

        await client.on_scramble(scramble(3))
        self.assertEqual(client.screen.timings, [1000, 2000])
        # Taken back, then made again and kept
        await client.on_scramble(scramble(3))
        self.assertEqual(client.screen.timings, [1000, 2000])
        client.count(solve(1.5))
        client.count(solve(0, DNF))
        await client.on_scramble(scramble(4))
        self.assertEqual(client.screen.timings, [1000, 2000, 1500])
        client.daemon.request.assert_awaited_once_with(  # type: ignore[attr-defined]
            'trainings.list', step='oll',
        )

    async def test_times_of_a_session_taken_back(self) -> None:
        """The attempt saved already is not one of those before it."""
        client = build_client()
        self.trainings(client, [1000, 2000, 1500])
        await client.learn()
        await client.on_scramble(scramble(3))
        self.assertEqual(client.screen.timings, [1000, 2000])
        client.count(solve(1.5))
        await client.on_scramble(scramble(4))
        self.assertEqual(client.screen.timings, [1000, 2000, 1500])

    async def test_times_made_elsewhere(self) -> None:
        """They are asked for again, and left out when out of reach."""
        for free_play, timings, found in (
                (False, [1000, 2000], [1000, 2000]), (False, [1000], []),
                (True, [1000, 2000], []),
        ):
            with self.subTest(free_play=free_play, timings=timings):
                client = build_client(*(['-f'] if free_play else []))
                self.trainings(client, timings)
                await client.on_scramble(scramble(3))
                self.assertEqual(client.screen.timings, found)

        client = build_client()
        client.daemon.request = AsyncMock(  # type: ignore[method-assign]
            side_effect=DaemonGoneError,
        )
        await client.on_scramble(scramble(3))
        self.assertEqual(client.screen.timings, [])

    @staticmethod
    def trainings(client: TrainClient, timings: list[int]) -> None:
        """Have the daemon tell the times of a case."""
        client.daemon.request.return_value = {  # type: ignore[attr-defined]
            'trainings': {'27': {'last_date': 1, 'timings': timings}},
        }

    async def test_results(self) -> None:
        """An attempt tells what the daemon made of it, on one screen."""
        card = make_card(State.Review, timedelta(days=9))
        rating = {
            'name': 'Good', 'applied': True, 'card': card.to_dict(),
            'breakdown': {
                'rating': 'Good', 'time_s': 2.4, 'executed_qtm': 11,
                'missed_qtm': 0, 'pauses': 1, 'tps': 4.5, 'score': 0.3,
            },
        }
        cases: list[tuple[
            bool, SolveFlag, dict[str, Any], list[str], list[str],
        ]] = [
            (True, '', rating, ['Good', 'How it was rated'], ['by hand']),
            (False, '', rating, ['New → Stable'], ['How it', 'by hand']),
            (False, '', {**rating, 'applied': False},
             ['Suggested', 'to rate', 'by hand'], []),
            (False, '', {}, ['Without a cube', '1 Again'], ['Card']),
            (False, DNF, {**rating, 'name': 'Again', 'breakdown': None},
             ['DNF', 'Again'], ['by hand', 'Ao5']),
        ]
        for explained, flag, given, told, silent in cases:
            with self.subTest(flag=flag, explained=explained, given=given):
                client = build_client(*(['-x'] if explained else []))
                await client.on_scramble(scramble(1))
                client.screen.counter = 1
                client.screen.rating = given
                with patch.object(SCREEN, 'present') as present:
                    client.screen.result_line(solve(1.5, flag), STATS, [])
                text = '\n'.join(
                    line.plain
                    for line in present.call_args.args[0](current_theme(), 100)
                )
                self.assertIn('OLL 27 #1', text)
                for words in told:
                    self.assertIn(words, text)
                for words in silent:
                    self.assertNotIn(words, text)

    async def test_verdicts(self) -> None:
        """What was decided is told, a rating with the card it makes."""
        card = make_card(State.Review, timedelta(days=9)).to_dict()
        for given, applied, name, told in (
                (3, False, 'Good', 'OLL 27 #1 rated Good · New → Stable'),
                (0, False, '', 'OLL 27 #1 saved, not rated'),
                (0, True, 'Good', 'OLL 27 #1 saved'),
        ):
            with self.subTest(told):
                client = build_client()
                await client.on_scramble(scramble(1))
                client.screen.counter = 1
                client.screen.rating = {'applied': True} if applied else {}
                client.state = 'saving'
                client.pending, client.shown = solve(1.5), True
                client.given = given
                with SCREEN.console.capture() as capture:
                    await client.on_train({
                        'case': '27', 'rating': name,
                        'card': card if name else None,
                    })
                self.assertIn(told, capture.get())
                self.assertEqual(client.reviewed, {'27'} if name else set())

    async def test_no_case(self) -> None:
        """Before the first case, there is nothing to train nor to ask."""
        client = build_client()
        client.screen.case = None
        with self.assertRaisesRegex(RuntimeError, 'No case'):
            client.screen.trained  # ruff: ignore[useless-expression]
        self.assertTrue(client.screen.attempt)
        client.sid = ''
        self.assertEqual(await client.read_cases(), {})


if __name__ == '__main__':
    unittest.main()
