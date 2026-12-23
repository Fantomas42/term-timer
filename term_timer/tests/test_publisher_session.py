"""
Tests for the publication of the session event stream.

No socket and no cube here: what the emission points owe the protocol is
that they publish, on the right topic, with the payload the specification
names. The publisher itself is tested against real sockets in
``test_publisher``.
"""
import unittest
from typing import Any
from unittest.mock import patch

from term_timer.driller import Driller
from term_timer.interface import SolveInterface
from term_timer.interface.state import State
from term_timer.publisher import DRILL_TOPIC
from term_timer.publisher import RECORD_TOPIC
from term_timer.publisher import SESSION_TOPICS
from term_timer.publisher import STATE_TOPIC
from term_timer.publisher import TRAIN_TOPIC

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
