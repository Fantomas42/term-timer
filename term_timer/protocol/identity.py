"""Who a player is: a key, and the proof of holding it."""
import binascii
import os
from base64 import b64decode
from base64 import b64encode
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from pathlib import Path
from typing import Final
from typing import Self

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.hazmat.primitives.serialization import NoEncryption
from cryptography.hazmat.primitives.serialization import PrivateFormat
from cryptography.hazmat.primitives.serialization import PublicFormat
from cryptography.hazmat.primitives.serialization import load_der_public_key
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from term_timer.protocol.frames import VERSION
from term_timer.protocol.frames import BadRequestError

# Digits of the fingerprint of a key naming its player
PLAYER_LENGTH: Final = 16


# Nobody else reads the key: who has it plays under the name of its owner
PRIVATE_MODE: Final = 0o600


class IdentityError(Exception):
    """The key of a player cannot be read, nor made."""


def proof_text(nonce: str, fingerprint: str) -> bytes:
    """
    Spell what a player signs.

    The certificate is in it: an arena cannot pass on the challenge of
    another one, and play there under the name of its guest.

    Args:
        nonce: What the arena asks to sign, never twice the same.
        fingerprint: The whole one of the certificate it shows.

    Returns:
        The text.

    """
    return '\n'.join(
        (f'term-timer/{ VERSION }', nonce, fingerprint),
    ).encode()


@dataclass(frozen=True)
class PublicIdentity:
    """
    A player, as the others know them.

    Attributes:
        key: Their public key.

    """

    key: Ed25519PublicKey

    @classmethod
    def read(cls, text: str) -> Self:
        """
        Read the key a player shows.

        Args:
            text: The key, DER in base64.

        Returns:
            Who it is, not proven yet.

        Raises:
            BadRequestError: It is no such key.

        """
        try:
            key = load_der_public_key(b64decode(text, validate=True))
        except (ValueError, binascii.Error) as error:
            msg = 'key is a public key, DER in base64'
            raise BadRequestError(msg) from error

        if not isinstance(key, Ed25519PublicKey):
            msg = 'key is an Ed25519 key'
            raise BadRequestError(msg)

        return cls(key)

    @property
    def der(self) -> bytes:
        """The key, spelled in the one way it can be."""
        return self.key.public_bytes(
            Encoding.DER, PublicFormat.SubjectPublicKeyInfo,
        )

    @property
    def text(self) -> str:
        """The key, the way a ``hello`` carries it."""
        return b64encode(self.der).decode()

    @property
    def player(self) -> str:
        """Identifier of the player."""
        return sha256(self.der).hexdigest()[:PLAYER_LENGTH]

    def signed(self, signature: str, nonce: str, fingerprint: str) -> bool:
        """
        Check that a player holds the key they show.

        Args:
            signature: What they answer, in base64.
            nonce: What they were asked to sign.
            fingerprint: The one of the certificate shown to them.

        Returns:
            True when they do.

        """
        try:
            self.key.verify(
                b64decode(signature, validate=True),
                proof_text(nonce, fingerprint),
            )
        except (InvalidSignature, ValueError):
            return False

        return True


@dataclass(frozen=True)
class Identity:
    """
    A player, on their own side.

    Attributes:
        key: Their private key, which never leaves them.

    """

    key: Ed25519PrivateKey

    @classmethod
    def generate(cls) -> Self:
        """
        Make a player nobody knows.

        Returns:
            Their identity.

        """
        return cls(Ed25519PrivateKey.generate())

    @classmethod
    def keep(cls, path: Path) -> Self:
        """
        Find the player of this machine, made the first time.

        A key that cannot be read is never written over: it is what a
        player is known by.

        Args:
            path: Where the key is.

        Returns:
            Their identity.

        Raises:
            IdentityError: It cannot be read, nor written.

        """
        try:
            if not path.exists():
                made = cls.generate()
                with open(
                        path, 'xb', opener=partial(os.open, mode=PRIVATE_MODE),
                ) as file:
                    file.write(made.pem)
                return made
            key = load_pem_private_key(path.read_bytes(), None)
        except (OSError, TypeError, ValueError) as error:
            msg = f'The key of the player cannot be read, { path }: { error }'
            raise IdentityError(msg) from error

        if not isinstance(key, Ed25519PrivateKey):
            msg = f'{ path } is not the key of a player'
            raise IdentityError(msg)

        return cls(key)

    @property
    def pem(self) -> bytes:
        """The key, as it is kept."""
        return self.key.private_bytes(
            Encoding.PEM, PrivateFormat.PKCS8, NoEncryption(),
        )

    @property
    def public(self) -> PublicIdentity:
        """What the others may know."""
        return PublicIdentity(self.key.public_key())

    def prove(self, nonce: str, fingerprint: str) -> str:
        """
        Prove who one is to an arena.

        Args:
            nonce: What it asks to sign.
            fingerprint: The one of the certificate it shows.

        Returns:
            The signature, in base64.

        """
        return b64encode(
            self.key.sign(proof_text(nonce, fingerprint)),
        ).decode()
