"""The link leading to the room of an arena."""
import re
from hashlib import sha256
from typing import Final
from typing import NamedTuple
from typing import Self

from term_timer.protocol.frames import BadRequestError

USUAL_PORT: Final = 5344

# Nothing that can be taken for something else, once read aloud
CODE_LETTERS: Final = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'

CODE_LENGTH: Final = 4

# Digits of the fingerprint a link carries
PRINT_LENGTH: Final = 32

PLACE_RE: Final = re.compile(
    r'(?P<address>[\w.-]+)(:(?P<port>\d{1,5}))?', re.ASCII,
)

LINK_RE: Final = re.compile(
    r'tt-arena://(?P<address>[\w.-]+):(?P<port>\d{1,5})'
    rf'/(?P<room>[{ CODE_LETTERS }]{{{ CODE_LENGTH }}})'
    rf'\?fp=(?P<print>[0-9a-f]{{{ PRINT_LENGTH }}})',
    re.ASCII,
)


def certificate_print(certificate: bytes) -> str:
    """
    Compute what tells a certificate from any other.

    Args:
        certificate: The certificate, in DER.

    Returns:
        Its SHA-256, in hexadecimal.

    """
    return sha256(certificate).hexdigest()


class Invitation(NamedTuple):
    """
    Where a room is, and how to be sure of it.

    Attributes:
        address: Address of the arena.
        port: Port it listens on.
        room: Code of the room.
        fingerprint: First digits of the one of its certificate.

    """

    address: str
    port: int
    room: str
    fingerprint: str

    @classmethod
    def read(cls, link: str) -> Self:
        """
        Read a link.

        Args:
            link: The link, as it is shared.

        Returns:
            What it says.

        Raises:
            BadRequestError: It is no such link.

        """
        found = LINK_RE.fullmatch(link.strip())
        if found is None:
            msg = f'Not an invitation: { link[:100]!r }'
            raise BadRequestError(msg)

        return cls(
            found['address'], int(found['port']),
            found['room'], found['print'],
        )

    @classmethod
    def locate(cls, place: str, room: str) -> Self:
        """
        Read an address and a code, given without a link.

        Args:
            place: Address of the arena, its port following it when it is
                not the usual one.
            room: Code of the room, in any case.

        Returns:
            What they say, no fingerprint being known.

        Raises:
            BadRequestError: They lead nowhere.

        """
        found = PLACE_RE.fullmatch(place.strip())
        code = room.strip().upper()
        if found is None:
            msg = f'Not the address of an arena: { place[:100]!r }'
            raise BadRequestError(msg)
        if len(code) != CODE_LENGTH or set(code) - set(CODE_LETTERS):
            msg = f'Not the code of a room: { room[:20]!r }'
            raise BadRequestError(msg)

        return cls(
            found['address'], int(found['port'] or USUAL_PORT), code, '',
        )

    @property
    def link(self) -> str:
        """The link, short enough for a line of a terminal."""
        return (
            f'tt-arena://{ self.address }:{ self.port }/{ self.room }'
            f'?fp={ self.fingerprint[:PRINT_LENGTH] }'
        )

    @property
    def url(self) -> str:
        """Address to connect to."""
        return f'wss://{ self.address }:{ self.port }/'

    def recognises(self, certificate: bytes) -> bool:
        """
        Tell whether a certificate is the one of the arena.

        Args:
            certificate: The certificate shown, in DER.

        Returns:
            True when it has the fingerprint of the link.

        """
        return (
            len(self.fingerprint) >= PRINT_LENGTH
            and certificate_print(certificate).startswith(self.fingerprint)
        )
