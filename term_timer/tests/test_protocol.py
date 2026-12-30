"""Tests for the frames of the protocol and the way to the daemon."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from term_timer.engine import events
from term_timer.protocol.build import fingerprint
from term_timer.protocol.discovery import DAEMON_FILE
from term_timer.protocol.discovery import DaemonAddress
from term_timer.protocol.discovery import DaemonLock
from term_timer.protocol.discovery import read_address
from term_timer.protocol.discovery import remove_address
from term_timer.protocol.discovery import write_address
from term_timer.protocol.frames import CUBE_ROTATION_RE
from term_timer.protocol.frames import CUBE_TOPICS
from term_timer.protocol.frames import FACE_MOVE_RE
from term_timer.protocol.frames import INFO_TOPIC
from term_timer.protocol.frames import MERGED_TOPICS
from term_timer.protocol.frames import RECORD_TOPIC
from term_timer.protocol.frames import RELOADED_TOPIC
from term_timer.protocol.frames import SOLVE_TOPIC
from term_timer.protocol.frames import STATS_TOPIC
from term_timer.protocol.frames import STICKY_TOPICS
from term_timer.protocol.frames import STOPPING_TOPIC
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.frames import decode
from term_timer.protocol.frames import encode


class TestFrames(unittest.TestCase):
    """What is written is read back, and nothing else is."""

    def test_round_trip(self) -> None:
        """A frame survives the wire, accents and dates included."""
        frame = {'type': 'event', 'data': {'clock': 2 ** 62, 'name': 'été'}}

        self.assertEqual(decode(encode(frame)), frame)
        self.assertNotIn(' ', encode(frame))

    def test_refused(self) -> None:
        """Anything but a JSON object in a text frame is refused."""
        for text in (
                '', '[]', '3', 'null', '{', '{"a": NaN}',
                b'{}', '[' * 200_000, '{"a": ' + '9' * 5000 + '}',
        ):
            with (
                    self.subTest(text=text[:10]),
                    self.assertRaises(BadRequestError),
            ):
                decode(text)

    def test_topics(self) -> None:
        """No topic is the prefix of another, and the sets agree."""
        topics = {
            *CUBE_TOPICS, *STICKY_TOPICS,
            RECORD_TOPIC, SOLVE_TOPIC, STOPPING_TOPIC, RELOADED_TOPIC,
            events.STEP_TOPIC, events.CANCEL_TOPIC, events.END_TOPIC,
        }

        for topic in topics:
            with self.subTest(topic=topic):
                self.assertEqual(
                    [other for other in topics if other.startswith(topic)],
                    [topic],
                )

        self.assertLessEqual(MERGED_TOPICS, CUBE_TOPICS)
        self.assertLessEqual({
            INFO_TOPIC, STATS_TOPIC, events.STATE_TOPIC,
            events.SCRAMBLE_TOPIC, events.PROGRESS_TOPIC,
            events.RESULT_TOPIC,
        }, STICKY_TOPICS)

    def test_moves(self) -> None:
        """A cube only turns its faces, a source its whole cube."""
        for move in ('U', "R'", 'F2', "B2'"):
            self.assertTrue(FACE_MOVE_RE.fullmatch(move))
        for move in ('', 'u', 'M', 'x', 'R3', 'R U', 'R@5', 'R\n'):
            self.assertFalse(FACE_MOVE_RE.fullmatch(move))
        self.assertTrue(CUBE_ROTATION_RE.fullmatch("y'"))
        self.assertFalse(CUBE_ROTATION_RE.fullmatch('U'))

    def test_error(self) -> None:
        """The state is only there when it is the reason."""
        self.assertEqual(
            ProtocolError('busy', 'A session is open').as_error,
            {'code': 'busy', 'message': 'A session is open'},
        )
        self.assertEqual(
            ProtocolError('wrong_state', 'No', 'saving').as_error['state'],
            'saving',
        )


class TestFields(unittest.TestCase):
    """Nothing a client sends is trusted."""

    def test_read(self) -> None:
        """Each field is read with its type, or its default."""
        fields = Fields({
            'text': 'a', 'flag': True, 'integer': 5.0, 'number': 1.5,
            'texts': ['a', 'b'],
        })

        self.assertEqual(fields.text('text'), 'a')
        self.assertEqual(fields.text('missing', 'b'), 'b')
        self.assertTrue(fields.flag('flag'))
        self.assertFalse(fields.flag('missing'))
        self.assertIsInstance(fields.integer('integer'), int)
        self.assertEqual(fields.integer('missing', 4), 4)
        self.assertEqual(fields.number('number', 0), 1.5)
        self.assertEqual(fields.texts('texts'), ['a', 'b'])
        self.assertEqual(Fields(None).texts('missing'), [])

    def test_refused(self) -> None:
        """Another type, a hole or an excess is refused."""
        fields = Fields({
            'text': 'a', 'flag': True, 'number': -1, 'half': 1.5,
            'texts': ['a', 1],
        })

        for read in (
                lambda: Fields([]),
                lambda: fields.text('missing'),
                lambda: fields.text('flag'),
                lambda: fields.flag('text'),
                lambda: fields.integer('missing'),
                lambda: fields.integer('flag'),
                lambda: fields.integer('half'),
                lambda: fields.integer('number', minimum=0),
                lambda: fields.integer('number', maximum=-2),
                lambda: fields.number('number', 0),
                lambda: fields.number('flag', 0),
                lambda: fields.texts('texts'),
                lambda: fields.texts('text'),
                lambda: fields.matching('text', FACE_MOVE_RE),
        ):
            with self.assertRaises(BadRequestError):
                read()


class TestDiscovery(unittest.TestCase):
    """The file saying where the daemon listens."""

    def setUp(self) -> None:
        """Prepare a home for the daemon."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.address = DaemonAddress(1, 41873, 'secret', '2.0.0', 5.5)

    def test_round_trip(self) -> None:
        """What is written is read back, by its owner alone."""
        write_address(self.address, self.home)

        self.assertEqual(read_address(self.home), self.address)
        self.assertEqual(self.address.url, 'ws://127.0.0.1:41873/')
        self.assertEqual(
            (self.home / DAEMON_FILE).stat().st_mode & 0o777, 0o600,
        )
        self.assertEqual(
            set(json.loads((self.home / DAEMON_FILE).read_text('utf-8'))),
            {'v', 'pid', 'port', 'token', 'version', 'started'},
        )

    def test_unreadable(self) -> None:
        """A file missing or damaged is no address."""
        self.assertIsNone(read_address(self.home))

        for content in ('', '[]', '{}', '{"pid": "a"}'):
            (self.home / DAEMON_FILE).write_text(content, 'utf-8')
            with self.subTest(content=content):
                self.assertIsNone(read_address(self.home))

    def test_remove(self) -> None:
        """A daemon only removes its own address."""
        write_address(self.address, self.home)

        remove_address('another', self.home)
        self.assertIsNotNone(read_address(self.home))

        remove_address('secret', self.home)
        self.assertIsNone(read_address(self.home))
        remove_address('secret', self.home)

    def test_lock(self) -> None:
        """A directory has one daemon."""
        first = DaemonLock(self.home)
        second = DaemonLock(self.home)

        self.assertTrue(second.free)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        self.assertFalse(second.free)

        first.release()
        self.assertTrue(second.acquire())
        second.release()

    def test_fingerprint(self) -> None:
        """The code has one name."""
        self.assertRegex(fingerprint(), r'^[0-9a-f]{10}$')
        self.assertEqual(fingerprint(), fingerprint())

    def test_lock_without_flock(self) -> None:
        """Where files cannot be locked, the directory is taken anyway."""
        lock = DaemonLock(self.home)
        with patch('term_timer.protocol.discovery.fcntl', None):
            self.assertTrue(lock.acquire())
        self.assertIsNotNone(lock.file)

        lock.release()
        lock.release()
        self.assertIsNone(lock.file)
