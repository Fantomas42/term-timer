"""A connection to an arena."""
import asyncio
import ssl
import time
from contextlib import suppress
from typing import Any
from typing import override

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from term_timer.client.connection import GoneError
from term_timer.client.connection import ServerClient
from term_timer.client.connection import UnreachableError
from term_timer.engine.room import Kind
from term_timer.logger import spawn
from term_timer.protocol.frames import CLOCK_TOPIC
from term_timer.protocol.frames import MAX_FRAME
from term_timer.protocol.frames import TELL_TOPIC
from term_timer.protocol.frames import Fields
from term_timer.protocol.frames import ProtocolError
from term_timer.protocol.frames import decode
from term_timer.protocol.frames import encode
from term_timer.protocol.identity import Identity
from term_timer.protocol.invitation import Invitation
from term_timer.protocol.invitation import certificate_print

# On a local network, a radio asleep included
WELCOME_DELAY = 10.0

# Seconds between two looks at a connection, and left to the arena to
# answer: as patient as the arena is, for both ends to give up together
PING_DELAY = 10.0

# Seconds left to an arena to answer a goodbye
CLOSE_DELAY = 2.0

ARENA_TOPICS = ('room.', 'match.', 'session.')


class ArenaUnreachableError(UnreachableError):
    """No arena answers there, or not the one of the invitation."""


class ArenaEndedError(ArenaUnreachableError):
    """The arena is over: nobody listens there, or another program does."""


class ArenaGoneError(GoneError):
    """The connection to the arena closed."""


def unsigned_secrecy() -> ssl.SSLContext:
    """
    Prepare a connection to a certificate nobody signed.

    Its fingerprint is what is checked, before anything is said.

    Returns:
        What encrypts the connection.

    """
    secrecy = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    secrecy.check_hostname = False
    secrecy.verify_mode = ssl.CERT_NONE

    return secrecy


async def ask_fingerprint(address: str, port: int) -> str:
    """
    See the certificate of an arena, and say nothing to it.

    Args:
        address: Its address.
        port: Its port.

    Returns:
        The whole fingerprint, for its player to compare.

    Raises:
        ArenaUnreachableError: Nobody answers.

    """
    try:
        async with asyncio.timeout(WELCOME_DELAY):
            _, writer = await asyncio.open_connection(
                address, port, ssl=unsigned_secrecy(),
            )
    except (OSError, TimeoutError) as error:
        msg = f'No arena at { address }:{ port }: { error or "no answer" }'
        raise ArenaUnreachableError(msg) from error

    shown = writer.get_extra_info('ssl_object').getpeercert(binary_form=True)
    # An arena waiting for more would hold the end of the encryption back
    writer.transport.abort()

    return certificate_print(shown)


class ArenaClient(ServerClient):
    """
    Conversation with an arena, as one of its players.

    The time is told as soon as it is asked for, whatever the rest of the
    client is busy with: the date of the GO depends on it.
    """

    gone_error = ArenaGoneError

    def __init__(  # ruff: ignore[too-many-parameters]
            self,
            name: str,
            invitation: Invitation,
            identity: Identity,
            *,
            player: str,
            kind: Kind = Kind.HUMAN,
            token: str = '',
            topics: tuple[str, ...] = ARENA_TOPICS,
    ) -> None:
        """
        Prepare a connection, not open yet.

        Args:
            name: What the program is.
            invitation: Where the arena is.
            identity: The key of the player.
            player: What the player is called.
            kind: Human or bot.
            token: The one of the arena, for who started it.
            topics: Prefixes of the topics it follows.

        """
        super().__init__(name, topics)

        self.invitation = invitation
        self.identity = identity
        self.player = player
        self.kind = kind
        self.token = token
        # Seconds the wall clock of the arena is ahead of this one
        self.ahead = 0.0

    @override
    async def open(self) -> dict[str, Any]:
        """
        Connect to the arena, and prove who one is.

        Returns:
            The welcome.

        Raises:
            ArenaUnreachableError: Nobody answers, or it refuses the
                player.
            ArenaEndedError: Its machine answers, and it is not there any
                more. It never comes back: its certificate went with it.

        """
        try:
            async with asyncio.timeout(WELCOME_DELAY):
                self.connection = await connect(
                    self.invitation.url,
                    ssl=unsigned_secrecy(),
                    compression=None,
                    max_size=MAX_FRAME,
                    # It is on the local network
                    proxy=None,
                    ping_interval=PING_DELAY,
                    ping_timeout=PING_DELAY,
                    close_timeout=CLOSE_DELAY,
                )
                fingerprint = self.recognise(self.connection.transport)
                await self.introduce(fingerprint)
        except (
                ArenaUnreachableError, OSError, TimeoutError,
                WebSocketException, ProtocolError,
        ) as error:
            if self.connection is not None:
                await self.connection.close()
            msg = (
                f'No arena at { self.invitation.address }:'
                f'{ self.invitation.port }: { error or "no answer" }'
            )
            if isinstance(error, (ArenaEndedError, ConnectionRefusedError)):
                raise ArenaEndedError(msg) from error
            raise ArenaUnreachableError(msg) from error

        self.reader = spawn(self.read(), f'read-{ self.cid }')

        return self.welcome

    def recognise(self, transport: asyncio.BaseTransport) -> str:
        """
        Check that it is the arena of the invitation.

        Args:
            transport: The connection.

        Returns:
            Whole fingerprint of its certificate.

        Raises:
            ArenaEndedError: It is another one.

        """
        shown = transport.get_extra_info('ssl_object').getpeercert(
            binary_form=True,
        )
        if not self.invitation.recognises(shown):
            msg = 'another certificate than the one of the invitation'
            raise ArenaEndedError(msg)

        return certificate_print(shown)

    async def introduce(self, fingerprint: str) -> None:
        """
        Say who one is, and prove it.

        Args:
            fingerprint: The one of the certificate of the arena.

        """
        connection = self.opened
        await connection.send(encode({
            **self.hello,
            **({'token': self.token} if self.token else {}),
            'identity': {
                'key': self.identity.public.text,
                'name': self.player,
                'kind': self.kind,
            },
        }))
        challenge = Fields(decode(await connection.recv()))
        await connection.send(encode({
            'type': 'proof',
            'signature': self.identity.prove(
                challenge.text('nonce'), fingerprint,
            ),
        }))
        self.welcome = decode(await connection.recv())

    @override
    async def take(self, frame: dict[str, Any]) -> None:
        """
        Take a frame, telling the time at once when it asks for it.

        Args:
            frame: What the arena sent.

        """
        if 'ts' in frame:
            self.ahead = frame['ts'] - time.time()

        if frame.get('topic') != CLOCK_TOPIC:
            await super().take(frame)
            return

        clock = self.clock()
        with suppress(ArenaGoneError):
            await self.send(
                TELL_TOPIC, ping=frame['data']['ping'], clock=clock,
            )

    @staticmethod
    @override
    def clock() -> int:
        """
        Date something seen now.

        Returns:
            The clock the keys and the moves are dated with.

        """
        return time.perf_counter_ns()
