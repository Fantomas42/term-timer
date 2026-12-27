"""What an arena is reached by: its certificate, and its address."""
import socket
import ssl
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1
from cryptography.hazmat.primitives.asymmetric.ec import generate_private_key
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.hazmat.primitives.serialization import NoEncryption
from cryptography.hazmat.primitives.serialization import PrivateFormat
from cryptography.x509.oid import NameOID

from term_timer.protocol.invitation import certificate_print

COMMON_NAME: Final = 'term-timer arena'

# A native client only looks at the fingerprint. Days are for a browser,
# on a machine whose clock may be wrong by some hours
VALIDITY: Final = timedelta(days=2)

# An address of the documentations, nobody's: nothing is sent to it
SOMEWHERE: Final = ('192.0.2.1', 9)

LOCALHOST: Final = '127.0.0.1'


class Certificate:
    """The certificate of an arena, made when it starts and never kept."""

    def __init__(self) -> None:
        """Make it, and sign it."""
        key = generate_private_key(SECP256R1())
        name = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, COMMON_NAME),
        ])
        now = datetime.now(UTC)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - VALIDITY)
            .not_valid_after(now + VALIDITY)
            .sign(key, SHA256())
        )

        self.fingerprint = certificate_print(
            certificate.public_bytes(Encoding.DER),
        )
        self.secrecy = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.secrecy.minimum_version = ssl.TLSVersion.TLSv1_3

        # Python only reads a key from a file. The directory is readable
        # by its owner alone, and gone right after
        with TemporaryDirectory(prefix='tt-arena-') as directory:
            path = Path(directory) / 'arena.pem'
            path.write_bytes(
                key.private_bytes(
                    Encoding.PEM, PrivateFormat.PKCS8, NoEncryption(),
                ) + certificate.public_bytes(Encoding.PEM),
            )
            self.secrecy.load_cert_chain(path)


def lan_address() -> str:
    """
    Find the address the other machines know this one by.

    Returns:
        The address the way out goes through, the one of this machine
        for itself when there is no network.

    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            # Without a connection, this only chooses the way
            probe.connect(SOMEWHERE)
        except OSError:
            return LOCALHOST

        return str(probe.getsockname()[0])
