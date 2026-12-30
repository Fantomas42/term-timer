"""Tests for the parts of an arena: its link, its keys, its clocks."""
import ssl
import stat
import sys
import unittest
from base64 import b64encode
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.hazmat.primitives.serialization import NoEncryption
from cryptography.hazmat.primitives.serialization import PrivateFormat
from cryptography.hazmat.primitives.serialization import PublicFormat

from term_timer.arena import __main__ as arena_process
from term_timer.arena.bot import Bot
from term_timer.arena.bot import main as bot_main
from term_timer.arena.bot import read_arguments
from term_timer.arena.clocks import ClientClock
from term_timer.arena.door import Certificate
from term_timer.arena.door import lan_address
from term_timer.arena.options import read_introduction
from term_timer.arena.options import read_match
from term_timer.arena.options import read_role
from term_timer.arena.options import read_rules
from term_timer.arena.options import readable
from term_timer.constants import SECOND
from term_timer.engine.room import Rules
from term_timer.protocol.frames import BadRequestError
from term_timer.protocol.frames import Fields
from term_timer.protocol.identity import Identity
from term_timer.protocol.identity import IdentityError
from term_timer.protocol.identity import PublicIdentity
from term_timer.protocol.identity import proof_text
from term_timer.protocol.invitation import USUAL_PORT
from term_timer.protocol.invitation import Invitation
from term_timer.protocol.invitation import certificate_print

PRINT = '9f2c61d07be84a35c1d2f09a6b7e4418'

LINK = f'tt-arena://192.168.1.20:5344/K7QM?fp={ PRINT }'

MS = SECOND // 1000


class TestInvitation(unittest.TestCase):
    """The link to a room."""

    def test_link(self) -> None:
        """A link is read, and spelled the same."""
        invitation = Invitation.read(f' { LINK }\n')
        self.assertEqual(
            invitation, ('192.168.1.20', 5344, 'K7QM', PRINT),
        )
        self.assertEqual(invitation.link, LINK)
        self.assertEqual(invitation.url, 'wss://192.168.1.20:5344/')
        self.assertLessEqual(len(LINK), 80)

    def test_misspelled(self) -> None:
        """A fingerprint cut short would let another certificate in."""
        for link in (
                '', 'https://192.168.1.20:5344/K7QM', LINK[:-1], f'{ LINK }0',
                LINK.replace('K7QM', 'K0QM'), LINK.replace('?fp=', '?'),
                LINK.replace(PRINT, ''), LINK.upper(),
        ):
            with self.subTest(link=link), self.assertRaises(BadRequestError):
                Invitation.read(link)

    def test_located(self) -> None:
        """An address and a code do without a link, in any case."""
        self.assertEqual(
            Invitation.locate('ann-pc.local', 'k7qm'),
            ('ann-pc.local', USUAL_PORT, 'K7QM', ''),
        )
        self.assertEqual(Invitation.locate('10.0.0.2:4000', 'K7QM').port, 4000)
        for place, room in (
                ('', 'K7QM'), ('a b', 'K7QM'), ('10.0.0.2:', 'K7QM'),
                ('10.0.0.2', 'K0QM'), ('10.0.0.2', 'K7QMM'),
        ):
            with (
                    self.subTest(place=place, room=room),
                    self.assertRaises(BadRequestError),
            ):
                Invitation.locate(place, room)

    def test_recognise(self) -> None:
        """Only the certificate of the arena has its fingerprint."""
        whole = certificate_print(b'arena')
        for fingerprint, recognised in (
                (whole, True), (whole[:32], True),
                (whole[:31], False), ('', False), (PRINT, False),
        ):
            with self.subTest(fingerprint=fingerprint):
                self.assertEqual(
                    Invitation('x', 1, 'K7QM', fingerprint)
                    .recognises(b'arena'),
                    recognised,
                )


class TestIdentity(unittest.TestCase):
    """The key of a player."""

    def test_proof(self) -> None:
        """A proof holds for one key, one challenge and one arena."""
        identity = Identity.generate()
        public = PublicIdentity.read(identity.public.text)
        proof = identity.prove('nonce', 'print')

        self.assertTrue(public.signed(proof, 'nonce', 'print'))
        self.assertFalse(public.signed(proof, 'other', 'print'))
        self.assertFalse(public.signed(proof, 'nonce', 'other'))
        self.assertFalse(
            Identity.generate().public.signed(proof, 'nonce', 'print'),
        )
        for signature in ('', 'AAAA', 'é', '!'):
            with self.subTest(signature=signature):
                self.assertFalse(public.signed(signature, 'nonce', 'print'))

    def test_kept(self) -> None:
        """A key is made once, for its owner alone, and read again."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'new' / 'identity.pem'
            path.parent.mkdir()
            kept = Identity.keep(path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(
                Identity.keep(path).public.text, kept.public.text,
            )

    def test_unreadable(self) -> None:
        """A key which cannot be read is never written over."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'identity.pem'
            for content in (b'', b'nonsense'):
                path.write_bytes(content)
                with (
                        self.subTest(content=content),
                        self.assertRaises(IdentityError),
                ):
                    Identity.keep(path)
                self.assertEqual(path.read_bytes(), content)

    def test_signed_text(self) -> None:
        """What is signed is the one of the contract."""
        self.assertEqual(
            proof_text('u8Zk1f', 'ab12'), b'term-timer/2\nu8Zk1f\nab12',
        )

    def test_player(self) -> None:
        """A player is named after their key."""
        identity = Identity.generate()
        self.assertRegex(identity.public.player, r'^[0-9a-f]{16}$')
        self.assertEqual(
            PublicIdentity.read(identity.public.text).player,
            identity.public.player,
        )

    def test_bad_keys(self) -> None:
        """What is no Ed25519 key is refused."""
        other = b64encode(X25519PrivateKey.generate().public_key().public_bytes(
            Encoding.DER, PublicFormat.SubjectPublicKeyInfo,
        )).decode()
        for text in ('', 'AAAA', '!', 'é', other):
            with self.subTest(text=text), self.assertRaises(BadRequestError):
                PublicIdentity.read(text)

    def test_another_kind_of_key(self) -> None:
        """A private key of another kind is no player, and stays there."""
        content = X25519PrivateKey.generate().private_bytes(
            Encoding.PEM, PrivateFormat.PKCS8, NoEncryption(),
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'identity.pem'
            path.write_bytes(content)
            with self.assertRaisesRegex(IdentityError, 'not the key'):
                Identity.keep(path)
            self.assertEqual(path.read_bytes(), content)


class TestBot(unittest.TestCase):
    """The time a bot takes."""

    def test_spread(self) -> None:
        """It stays around the time asked, or is that time."""
        invitation = Invitation.read(LINK)
        times = {
            Bot(invitation, name='B', time=20, spread=15).draw_time()
            for _ in range(200)
        }
        self.assertGreater(len(times), 100)
        self.assertGreaterEqual(min(times), 17)
        self.assertLessEqual(max(times), 23)
        self.assertEqual(Bot(invitation, name='B', time=20).draw_time(), 20)

    def test_arguments(self) -> None:
        """A bot takes a time, spread a little or not."""
        options = read_arguments([LINK, '--time', '12', '--spread', '0'])
        self.assertEqual((options.time, options.spread), (12.0, 0.0))
        for wrong in (
                ('--time', '0'), ('--spread', '100'), ('--spread', '-1'),
        ):
            with (
                    self.subTest(wrong),
                    redirect_stderr(StringIO()) as error,
                    self.assertRaises(SystemExit),
            ):
                read_arguments([LINK, *wrong])
            self.assertIn('a time over 0', error.getvalue())

    def test_interrupted(self) -> None:
        """A bot stopped by hand is no failure, a bad link is one."""
        with patch.object(Bot, 'play', side_effect=KeyboardInterrupt):
            self.assertEqual(bot_main([LINK]), 0)
        with redirect_stderr(StringIO()):
            self.assertEqual(bot_main(['nowhere']), 1)

    def test_there_already(self) -> None:
        """A cube in the state asked for is not turned."""
        bot = Bot(Invitation.read(LINK), name='B', time=20)
        self.assertEqual(len(bot.path(bot.cube.facelets)), 0)


class TestDoor(unittest.TestCase):
    """The certificate, and the address."""

    def test_certificate(self) -> None:
        """Each arena has its own, and its key stays nowhere."""
        # The one of the machine has the arenas of the other tests
        with (
            TemporaryDirectory() as place,
            patch('tempfile.tempdir', place),
        ):
            first, second = Certificate(), Certificate()
            self.assertEqual([*Path(place).iterdir()], [])
        self.assertRegex(first.fingerprint, r'^[0-9a-f]{64}$')
        self.assertNotEqual(first.fingerprint, second.fingerprint)
        self.assertEqual(
            first.secrecy.minimum_version, ssl.TLSVersion.TLSv1_3,
        )

    def test_address(self) -> None:
        """The address is one of this machine."""
        self.assertRegex(lan_address(), r'^\d+(\.\d+){3}$')

    def test_no_network(self) -> None:
        """Without a network, the machine is its own address."""
        with patch(
                'term_timer.arena.door.socket.socket.connect',
                side_effect=OSError,
        ):
            self.assertEqual(lan_address(), '127.0.0.1')

    def test_crash(self) -> None:
        """An arena that crashes writes it down, and says it failed."""
        with (
                patch.object(sys, 'argv', ['arena']),
                patch.object(
                    arena_process, 'serve', side_effect=OSError('No'),
                ),
                patch('logging.basicConfig'),
                self.assertLogs('term_timer.arena', 'ERROR') as log,
        ):
            self.assertEqual(arena_process.main(), 1)
        self.assertIn('The arena crashed', log.output[0])


class TestClocks(unittest.TestCase):
    """The clock of a client, through the network."""

    def test_offset(self) -> None:
        """The clock is taken for read halfway."""
        clock = ClientClock()
        ping = clock.ask(1000 * MS)
        self.assertEqual(
            clock.tell(ping, 5000 * MS, 1010 * MS), 3995 * MS,
        )

    def test_fastest(self) -> None:
        """The fastest exchange is believed, for a minute."""
        clock = ClientClock()
        clock.tell(clock.ask(0), 7 * SECOND, 2 * MS)
        fast = 7 * SECOND - MS
        slow = clock.tell(
            clock.ask(SECOND), 8 * SECOND + 300 * MS, SECOND + 400 * MS,
        )
        self.assertEqual(slow, fast)

        late = 61 * SECOND
        self.assertEqual(
            clock.tell(clock.ask(late), late, late + 20 * MS), -10 * MS,
        )

    def test_unknown(self) -> None:
        """An answer to nothing, twice the same or too late is refused."""
        clock = ClientClock()
        with self.assertRaises(BadRequestError):
            clock.tell(1, 0, 0)
        ping = clock.ask(0)
        clock.tell(ping, 0, 0)
        with self.assertRaises(BadRequestError):
            clock.tell(ping, 0, 0)

        forgotten = clock.ask(0)
        clock.ask(61 * SECOND)
        self.assertEqual(len(clock.pending), 1)
        with self.assertRaises(BadRequestError):
            clock.tell(forgotten, 0, 61 * SECOND)

    def test_opening(self) -> None:
        """Eight questions come first."""
        clock = ClientClock()
        for _ in range(7):
            clock.ask(0)
        self.assertTrue(clock.opening)
        clock.ask(0)
        self.assertFalse(clock.opening)


class TestOptions(unittest.TestCase):
    """What the clients ask for."""

    def test_readable(self) -> None:
        """Nothing drives the terminal of the others."""
        self.assertEqual(readable(' No\x1b[31m\u202eël\n ', 24), 'No[31mël')
        self.assertEqual(readable('abcdef', 3), 'abc')

    @staticmethod
    def introduce(**changes: Any) -> Fields:  # ruff: ignore[any-type]
        """
        Spell a first frame.

        Returns:
            The frame.

        """
        return Fields({'identity': {
            'key': Identity.generate().public.text, 'name': 'Noël',
            'kind': 'bot', **changes,
        }})

    def test_introduction(self) -> None:
        """A player has a key, a name and a kind."""
        introduction = read_introduction(self.introduce())
        self.assertEqual(
            (introduction.name, introduction.kind), ('Noël', 'bot'),
        )
        for changes in (
                {'key': 'x'}, {'key': None}, {'name': ''}, {'name': '\x1b'},
                {'name': 'x' * 25}, {'name': 3}, {'kind': 'dog'},
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaises(BadRequestError),
            ):
                read_introduction(self.introduce(**changes))
        with self.assertRaises(BadRequestError):
            read_introduction(Fields({}))

    def test_rules(self) -> None:
        """The rules are those asked for, the usual ones otherwise."""
        self.assertEqual(read_rules(Fields({})), Rules())
        self.assertEqual(
            read_rules(Fields({'matches': 3, 'unknown': 'x'})),
            Rules(matches=3),
        )
        for rules in (
                {'matches': 0}, {'matches': 1.5}, {'countdown': 1},
                {'cube_size': 4}, {'pause': -1}, {'pause': 1e300},
                {'matches': 'x'}, {'solve_within': True},
        ):
            with self.subTest(rules=rules), self.assertRaises(BadRequestError):
                read_rules(Fields(rules))

    def test_match(self) -> None:
        """A player sends how they hold the cube, and their method."""
        request = read_match('K7QM', 5, Fields({}))
        self.assertEqual(
            request.as_options, {'orientation': 'UF', 'method': 'cf4op'},
        )
        request = read_match('K7QM', 5, Fields(
            {'options': {'orientation': 'DF', 'method': 'lbl'}},
        ))
        self.assertEqual(
            request.as_options, {'orientation': 'DF', 'method': 'lbl'},
        )
        for options in ({'orientation': 'auto'}, {'method': 'x'}):
            with (
                self.subTest(options=options),
                self.assertRaises(BadRequestError),
            ):
                read_match('K7QM', 5, Fields({'options': options}))

    def test_role(self) -> None:
        """One comes to play, unless said otherwise."""
        self.assertEqual(read_role(Fields({})), 'player')
        self.assertEqual(
            read_role(Fields({'role': 'spectator'})), 'spectator',
        )
        with self.assertRaises(BadRequestError):
            read_role(Fields({'role': 'host'}))
