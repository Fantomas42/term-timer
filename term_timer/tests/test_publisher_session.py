"""
Tests for the publication of the session event stream.

No socket and no cube here: what the emission points owe the protocol is
that they publish, on the right topic, with the payload the specification
names. The publisher itself is tested against real sockets in
``test_publisher``.
"""
import asyncio
import unittest
from datetime import UTC
from datetime import datetime
from random import Random
from typing import Any
from unittest.mock import MagicMock
from unittest.mock import patch

from cubing_algs.algorithm import Algorithm
from cubing_algs.cases.case import Case
from fsrs import Card
from fsrs import Rating

from term_timer.driller import Driller
from term_timer.fsrs.storage import CaseTraining
from term_timer.fsrs.storage import Trainings
from term_timer.interface import SolveInterface
from term_timer.interface.state import State
from term_timer.publisher import DRILL_TOPIC
from term_timer.publisher import RECORD_TOPIC
from term_timer.publisher import SESSION_TOPICS
from term_timer.publisher import STATE_TOPIC
from term_timer.publisher import TRAIN_TOPIC
from term_timer.solve import Solve
from term_timer.trainer import Trainer

Message = tuple[str, dict[str, Any]]


class RecordingPublisher:
    """A publisher writing down what it is handed, and nothing else."""

    def __init__(self, *, active: bool = True) -> None:
        """Prepare an empty recorder, active unless told otherwise."""
        self.active = active
        self.messages: list[Message] = []

    def publish(self, topic: str, data: dict[str, Any]) -> None:
        """
        Record one published message.

        Args:
            topic: Topic of the message.
            data: Payload of the message.

        """
        self.messages.append((topic, data))

    def only(self, topic: str) -> dict[str, Any]:
        """
        Return the payload of the single message of a topic.

        Args:
            topic: Topic expected exactly once.

        Returns:
            The payload published on that topic.

        Raises:
            AssertionError: When the topic was not published exactly once.

        """
        payloads = [data for name, data in self.messages if name == topic]

        if len(payloads) != 1:
            msg = f'Expected one { topic }, got { len(payloads) }'
            raise AssertionError(msg)

        return payloads[0]

    def payloads(self, topic: str) -> list[dict[str, Any]]:
        """
        Return every payload published on a topic, in order.

        Args:
            topic: Topic to collect.

        Returns:
            The payloads published on that topic.

        """
        return [data for name, data in self.messages if name == topic]

    @classmethod
    def patched_into(
            cls,
            case: unittest.TestCase,
            *modules: str,
    ) -> 'RecordingPublisher':
        """
        Stand in for the publisher singleton of every module named.

        The singleton is read where it is imported, and one emission
        point can now travel through several modules: a record found by
        the series reporter is published by it, for the timer and the
        trainer alike.

        Args:
            case: The test case the patches are undone for.
            modules: The modules whose ``PUBLISHER`` is stood in for.

        Returns:
            The recorder every named module now publishes through.

        """
        publisher = cls()

        for module in modules:
            patcher = patch(f'{ module }.PUBLISHER', publisher)
            patcher.start()
            case.addCleanup(patcher.stop)

        return publisher


class StateTestCase(unittest.TestCase):
    """The nine states of a solve, published where they are set."""

    def setUp(self) -> None:
        """Patch the singleton the state mixin publishes through."""
        self.publisher = RecordingPublisher.patched_into(
            self, 'term_timer.interface.state',
        )

        self.state = State()

    def test_a_transition_is_published(self) -> None:
        """Setting a state broadcasts it on its own topic."""
        self.state.set_state('solving')

        data = self.publisher.only(STATE_TOPIC)

        self.assertEqual(data['state'], 'solving')

    def test_the_previous_state_travels_with_the_new_one(self) -> None:
        """
        A transition is a pair, not a value.

        A subscriber arriving mid-session reads where the session comes
        from without having to remember what it never received.
        """
        self.state.set_state('scrambled')
        self.state.set_state('solving')

        states = [
            (data['previous'], data['state'])
            for data in self.publisher.payloads(STATE_TOPIC)
        ]

        self.assertEqual(states, [('', 'scrambled'), ('scrambled', 'solving')])

    def test_the_given_timestamp_is_the_published_instant(self) -> None:
        """The stopwatch dates its own transitions, the state obeys."""
        self.state.set_state('solving', 1234)

        self.assertEqual(self.publisher.only(STATE_TOPIC)['at'], 1234)

    def test_an_instant_is_taken_when_none_is_given(self) -> None:
        """A transition always carries an instant, dated on the spot."""
        self.state.set_state('init')

        self.assertGreater(self.publisher.only(STATE_TOPIC)['at'], 0)

    def test_the_state_is_still_set_and_signalled(self) -> None:
        """Publication is a side effect, the transition is the job."""
        self.state.set_state('saving')

        self.assertEqual(self.state.state, 'saving')
        self.assertTrue(self.state.state_event.is_set())


class IdleStateTestCase(unittest.TestCase):
    """The real singleton, bound to nothing, on the state path."""

    def test_an_idle_publisher_changes_nothing(self) -> None:
        """A session that publishes nothing runs exactly the same."""
        state = State()

        state.set_state('init')

        self.assertEqual(state.state, 'init')


class RecordTestCase(unittest.TestCase):
    """The records a solve breaks, published where they are found."""

    def setUp(self) -> None:
        """Patch the singletons the records are published through."""
        self.publisher = RecordingPublisher.patched_into(
            self, 'term_timer.interface.series',
        )

    def test_a_record_carries_its_delta(self) -> None:
        """The value, the one it beat, and what separates them."""
        timer = SolveInterface()
        timer.counter = 3

        timer.publish_records([('single', 8_000, 10_000)], 'session')

        data = self.publisher.only(RECORD_TOPIC)

        self.assertEqual(data['kind'], 'single')
        self.assertEqual(data['scope'], 'session')
        self.assertEqual(data['value'], 8_000)
        self.assertEqual(data['previous'], 10_000)
        self.assertEqual(data['delta'], -2_000)
        self.assertEqual(data['counter'], 3)

    def test_every_broken_record_gets_its_message(self) -> None:
        """A solve breaking a single and an average publishes both."""
        timer = SolveInterface()

        timer.publish_records(
            [('single', 8_000, 10_000), ('ao5', 9_000, 11_000)], 'session',
        )

        kinds = [
            data['kind'] for data in self.publisher.payloads(RECORD_TOPIC)
        ]

        self.assertEqual(kinds, ['single', 'ao5'])


class TrainingTestCase(unittest.TestCase):
    """A saved training attempt, with the card it just moved."""

    def setUp(self) -> None:
        """Patch the singletons the trainer publishes through."""
        self.publisher = RecordingPublisher.patched_into(
            self, 'term_timer.trainer', 'term_timer.interface.series',
        )

        self.trainer = Trainer(
            step='oll',
            case_codes=[],
            oldest=0,
            slowest=0,
            random=0,
            new_cases_limit=5,
            filters=[],
            states=[],
            free_play=False,
            show_solution=False,
            show_breakdown=False,
            show_cube=False,
            metronome=0,
            orientation='DF',
            rng=Random(),  # noqa: S311
        )
        self.case = self.trainer.cases[0].case
        self.solve = Solve(0, 1_000_000_000, Algorithm(), moves='R@0 U@100')

    def test_the_attempt_names_its_case(self) -> None:
        """Step, family and code, so a subscriber knows what was drilled."""
        self.trainer.publish_training(
            self.case, self.solve, Rating.Good, dnf=False,
        )

        data = self.publisher.only(TRAIN_TOPIC)

        self.assertEqual(data['step'], self.trainer.step_label)
        self.assertEqual(data['case'], self.case.code)
        self.assertEqual(data['family'], self.case.family)
        self.assertEqual(data['algorithm'], str(self.solve.reconstruction))
        self.assertNotIn('@', data['algorithm'])

    def test_the_applied_rating_is_published(self) -> None:
        """The rating is the one saved, not the one previewed."""
        self.trainer.publish_training(
            self.case, self.solve, Rating.Again, dnf=True,
        )

        data = self.publisher.only(TRAIN_TOPIC)

        self.assertEqual(data['rating'], 'Again')
        self.assertTrue(data['dnf'])

    def test_a_skipped_rating_leaves_the_field_empty(self) -> None:
        """A free play or manual skip rates nothing, and says so."""
        self.trainer.publish_training(
            self.case, self.solve, None, dnf=False,
        )

        self.assertEqual(self.publisher.only(TRAIN_TOPIC)['rating'], '')

    def test_the_card_state_and_due_date_travel_along(self) -> None:
        """
        The schedule is the point of a training session.

        A hook posting "next review" needs the date the file was just
        written with, not one it would have to recompute.
        """
        card = Card()
        self.trainer.trainings.cases[self.case.code] = CaseTraining(
            code=self.case.code,
            last_date=0,
            timings=[],
            fsrs_card=card,
        )

        self.trainer.publish_training(
            self.case, self.solve, Rating.Good, dnf=False,
        )

        data = self.publisher.only(TRAIN_TOPIC)

        self.assertEqual(data['due'], card.due)
        self.assertEqual(data['state'], card.state.name)

    def test_an_untracked_case_carries_no_schedule(self) -> None:
        """A case FSRS never saw has no card to report."""
        self.trainer.trainings.cases.pop(self.case.code, None)

        self.trainer.publish_training(
            self.case, self.solve, None, dnf=False,
        )

        data = self.publisher.only(TRAIN_TOPIC)

        self.assertIsNone(data['due'])
        self.assertEqual(data['state'], '')

    def test_a_silent_session_publishes_nothing(self) -> None:
        """Nobody listening, nothing looked up."""
        self.publisher.active = False

        self.trainer.publish_training(
            self.case, self.solve, Rating.Good, dnf=False,
        )

        self.assertEqual(self.publisher.messages, [])

    def test_a_dnf_breaks_no_record(self) -> None:
        """
        A DNF records no timing, so it runs no comparison.

        Nothing is compared, nothing is celebrated, and nothing reaches
        the record topic.
        """
        self.trainer.console = MagicMock()

        with patch('term_timer.trainer.SOUND_PLAYER'):
            self.trainer.dnf_line()

        self.assertEqual(self.publisher.payloads(RECORD_TOPIC), [])

    def test_a_training_record_is_scoped_to_its_case(self) -> None:
        """
        A training record beats the history of one case, not a session.

        The pool it is read against is every timing that case ever got,
        so the case travels along and the scope says so: two sessions of
        the same case keep on breaking the same records.
        """
        self.trainer.counter = 4

        self.trainer.publish_records(
            [('single', 8_000, 10_000)], 'case', self.case.code,
        )

        data = self.publisher.only(RECORD_TOPIC)

        self.assertEqual(data['kind'], 'single')
        self.assertEqual(data['scope'], 'case')
        self.assertEqual(data['case'], self.case.code)
        self.assertEqual(data['value'], 8_000)
        self.assertEqual(data['previous'], 10_000)
        self.assertEqual(data['delta'], -2_000)
        self.assertEqual(data['counter'], 4)

    def test_every_broken_training_record_gets_its_message(self) -> None:
        """A case beating a single and an average publishes both."""
        self.trainer.publish_records(
            [('single', 8_000, 10_000), ('ao5', 9_000, 11_000)],
            'case', self.case.code,
        )

        kinds = [
            data['kind'] for data in self.publisher.payloads(RECORD_TOPIC)
        ]

        self.assertEqual(kinds, ['single', 'ao5'])

    def test_a_free_play_attempt_says_it_leaves_nothing(self) -> None:
        """
        Free play writes no training file, but it happened.

        The flag is what tells a subscriber whether the attempt left
        anything behind: a client recording a session must not mistake
        a free play run for a drilled one.
        """
        self.trainer.free_play = True

        self.trainer.publish_training(
            self.case, self.solve, None, dnf=False,
        )

        data = self.publisher.only(TRAIN_TOPIC)

        self.assertTrue(data['free_play'])
        self.assertEqual(data['rating'], '')

    def test_a_drilled_attempt_is_not_free_play(self) -> None:
        """The recorded attempts say so too, from the first version."""
        self.trainer.publish_training(
            self.case, self.solve, Rating.Good, dnf=False,
        )

        self.assertFalse(self.publisher.only(TRAIN_TOPIC)['free_play'])

    def test_nothing_broken_publishes_nothing(self) -> None:
        """An attempt beating no record leaves the topic silent."""
        self.trainer.publish_records([], 'case', self.case.code)

        self.assertEqual(self.publisher.payloads(RECORD_TOPIC), [])


class TrainingRecordInstantTestCase(unittest.IsolatedAsyncioTestCase):
    """A training record leaves the session where it is celebrated."""

    CASE_CODE = 'T'

    def setUp(self) -> None:
        """Patch the singletons the trainer publishes through."""
        self.publisher = RecordingPublisher.patched_into(
            self, 'term_timer.trainer', 'term_timer.interface.series',
        )

    def make_trainer(self) -> Trainer:
        """
        Build a no-Bluetooth PLL trainer holding one slow timing.

        Returns:
            A Trainer whose only recorded timing is there to be beaten.

        """
        empty = Trainings(method='CFOP', step='PLL', cases={})
        with patch(
            'term_timer.trainer.load_trainings', return_value=empty,
        ):
            trainer = Trainer(
                step='pll',
                case_codes=[self.CASE_CODE],
                oldest=0,
                slowest=0,
                random=0,
                new_cases_limit=5,
                filters=[],
                states=[],
                free_play=False,
                show_solution=False,
                show_breakdown=False,
                show_cube=False,
                metronome=0,
                orientation='DF',
                rng=Random(),  # noqa: S311
            )
        trainer.bluetooth_interface = None
        trainer.console = MagicMock()
        trainer.date = datetime.now(tz=UTC).timestamp()
        trainer.trainings.add_timing(
            self.CASE_CODE, 10_000, int(trainer.date),
        )
        return trainer

    def selected_case(self, trainer: Trainer) -> Case:
        """
        Give the case the trainer was restricted to.

        Returns:
            The Case matching CASE_CODE.

        """
        return next(
            tc.case for tc in trainer.cases if tc.case.code == self.CASE_CODE
        )

    def beat_the_record(self, trainer: Trainer) -> Solve:
        """
        Run the attempt beating the timing the case already had.

        Returns:
            The attempt that was displayed.

        """
        trainer.elapsed_time = 8_000_000_000
        solve = Solve(
            date=trainer.date,
            time=trainer.elapsed_time,
            scramble="R U R' U'",
            moves=None,
        )

        with patch('term_timer.trainer.SOUND_PLAYER'):
            trainer.solve_line(solve, self.selected_case(trainer))

        return solve

    async def discard(self, trainer: Trainer, solve: Solve) -> None:
        """
        Throw the attempt away at the save prompt.

        Args:
            trainer: The trainer running the attempt.
            solve: The attempt being thrown away.

        """
        async def fake_getch(_mode: str, *_: object) -> str:
            await asyncio.sleep(0)
            return 'z'

        with (
            patch('term_timer.trainer.save_trainings'),
            patch('term_timer.trainer.SOUND_PLAYER'),
            patch.object(trainer, 'getch', side_effect=fake_getch),
        ):
            await trainer.save_training(self.selected_case(trainer), solve)

    async def test_the_record_is_published_where_it_is_celebrated(
            self,
    ) -> None:
        """The line announcing the PB and the message agree, at once."""
        trainer = self.make_trainer()

        self.beat_the_record(trainer)

        data = self.publisher.only(RECORD_TOPIC)

        self.assertEqual(data['kind'], 'single')
        self.assertEqual(data['case'], self.CASE_CODE)
        self.assertEqual(data['value'], 8_000_000_000)
        self.assertEqual(data['previous'], 10_000_000_000)

    async def test_a_discarded_attempt_keeps_the_record_it_broke(
            self,
    ) -> None:
        """
        A record is a record, saved or not.

        The prompt drops the timing the comparison was read against, it
        does not undo the comparison: the attempt happened, the record
        was announced, and the stream said so before the prompt.
        """
        trainer = self.make_trainer()
        solve = self.beat_the_record(trainer)

        await self.discard(trainer, solve)

        self.assertEqual(len(self.publisher.payloads(RECORD_TOPIC)), 1)


class DrillTestCase(unittest.TestCase):
    """The reps of a drill, the only trace a drill leaves."""

    def setUp(self) -> None:
        """Patch the singleton the driller publishes through."""
        self.publisher = RecordingPublisher.patched_into(
            self, 'term_timer.driller',
        )

    @staticmethod
    def build_driller() -> Driller:
        """
        Build a driller with one rep already timed.

        Returns:
            The driller, its piles filled as a finished rep leaves them.

        """
        driller = Driller(
            algorithm="R U R' U'",
            times=0,
            duration=0,
            orientation='UF',
            countdown=0,
            metronome=0,
        )
        driller.rep_times.append(1_200_000_000)
        driller.rep_tps.append(5.0)
        driller.rep_fluencies.append(80)
        return driller

    def test_a_rep_is_published(self) -> None:
        """What the rep line prints is what the stream says."""
        driller = self.build_driller()
        driller.counter = 3

        driller.publish_rep()

        data = self.publisher.only(DRILL_TOPIC)

        self.assertEqual(data['algorithm'], "R U R' U'")
        self.assertEqual(data['htm'], 4)
        self.assertEqual(data['time'], 1_200_000_000)
        self.assertEqual(data['tps'], 5.0)
        self.assertEqual(data['fluency'], 80)
        self.assertEqual(data['counter'], 3)

    def test_a_silent_session_publishes_nothing(self) -> None:
        """Nobody listening means a drill running exactly the same."""
        self.publisher.active = False
        driller = self.build_driller()

        driller.publish_rep()

        self.assertEqual(self.publisher.messages, [])


class SessionTopicsTestCase(unittest.TestCase):
    """The emission points and the declared namespace agree."""

    def test_every_wired_topic_is_declared(self) -> None:
        """A topic published without being declared escapes the rules."""
        wired = {
            STATE_TOPIC, RECORD_TOPIC, TRAIN_TOPIC, DRILL_TOPIC,
        }

        self.assertTrue(wired.issubset(set(SESSION_TOPICS)))


if __name__ == '__main__':
    unittest.main()
