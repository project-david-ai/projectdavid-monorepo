"""The deployment's egress CA (spec 016, contracts/egress-and-abuse.md, section 3, step 2).

The proxy ends the guest's TLS with a certificate for the tunnel's name, signed by this CA. Only
the CA's certificate reaches a guest (``ca.pem`` beside the session's socket), and nothing but
the guests of coding sessions trusts it. The key stays in the proxy's memory: it is read once,
before the proxy drops its privileges, and a leaf's own key never touches a disk for longer than
``ssl`` needs to load it.
"""

from __future__ import annotations

import datetime
import os
import ssl
import tempfile
import threading
from collections import OrderedDict

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

#: How long a leaf certificate is valid, and how soon before its end a new one is made.
LEAF_DAYS = 7
LEAF_RENEW = datetime.timedelta(days=1)
#: The most host names whose TLS settings are kept at once.
MAX_CACHED = 1024


class CAError(ValueError):
    """The CA files are missing or not a CA. Its text never holds a key or a path."""


def create_ca(
    common_name: str = "Project David coding egress CA", days: int = 3650
) -> tuple[bytes, bytes]:
    """A new CA: its certificate and its private key, both PEM (tests and tools)."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(hours=1))
        .not_valid_after(now + datetime.timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    return (
        certificate.public_bytes(serialization.Encoding.PEM),
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
    )


def ensure_ca(cert_file: str, key_file: str) -> bool:
    """Create the deployment's CA at these two paths when neither exists; True if created.

    The proxy calls it on its first start with network on, as root and before it reads the CA,
    for the files in its own volume. An existing CA is never replaced, and a CA with one of its
    two files missing stops the proxy instead of being made again (its guests would no longer
    trust the new one)."""
    present = [os.path.lexists(cert_file), os.path.lexists(key_file)]
    if all(present):
        return False
    if any(present):
        raise CAError("The egress CA is incomplete: one of its two files is missing.")
    for path in {os.path.dirname(cert_file), os.path.dirname(key_file)}:
        os.makedirs(path, mode=0o700, exist_ok=True)
    cert_pem, key_pem = create_ca()
    for path, data, mode in ((key_file, key_pem, 0o600), (cert_file, cert_pem, 0o644)):
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
    return True


class EgressCA:
    """The CA's certificate and key, and the TLS settings of each tunnel's name."""

    def __init__(self, cert_pem: bytes, key_pem: bytes):
        try:
            self.certificate = x509.load_pem_x509_certificate(cert_pem)
            self.key = serialization.load_pem_private_key(key_pem, password=None)
        except (ValueError, TypeError):
            raise CAError(
                "The egress CA files are not a certificate and its key."
            ) from None
        if not isinstance(self.key, (ec.EllipticCurvePrivateKey, rsa.RSAPrivateKey)):
            raise CAError("The egress CA key is not an RSA or EC key.")
        try:
            constraints = self.certificate.extensions.get_extension_for_class(
                x509.BasicConstraints
            ).value
        except x509.ExtensionNotFound:
            raise CAError("The egress CA certificate is not a CA.") from None
        if not constraints.ca:
            raise CAError("The egress CA certificate is not a CA.")
        public = serialization.PublicFormat.SubjectPublicKeyInfo
        if self.certificate.public_key().public_bytes(
            serialization.Encoding.DER, public
        ) != self.key.public_key().public_bytes(serialization.Encoding.DER, public):
            raise CAError("The egress CA key does not belong to its certificate.")
        self.cert_pem = self.certificate.public_bytes(serialization.Encoding.PEM)
        # One key for every leaf of this process; each leaf names one host.
        self._leaf_key = ec.generate_private_key(ec.SECP256R1())
        self._leaf_key_pem = self._leaf_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        self._contexts: OrderedDict[str, tuple[ssl.SSLContext, datetime.datetime]] = (
            OrderedDict()
        )
        self._lock = threading.Lock()

    @classmethod
    def from_files(cls, cert_file: str, key_file: str) -> "EgressCA":
        try:
            with open(cert_file, "rb") as handle:
                cert_pem = handle.read()
            with open(key_file, "rb") as handle:
                key_pem = handle.read()
        except OSError:
            raise CAError("The egress CA files cannot be read.") from None
        return cls(cert_pem, key_pem)

    def leaf(self, host: str) -> tuple[bytes, datetime.datetime]:
        """A certificate for ``host`` signed by the CA (PEM), and when it ends."""
        now = datetime.datetime.now(datetime.timezone.utc)
        ends = min(
            now + datetime.timedelta(days=LEAF_DAYS),
            self.certificate.not_valid_after_utc,
        )
        ca_key_id = x509.SubjectKeyIdentifier.from_public_key(
            self.certificate.public_key()
        )
        certificate = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)]))
            .issuer_name(self.certificate.subject)
            .public_key(self._leaf_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(hours=1))
            .not_valid_after(ends)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=False,
                    crl_sign=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                True,
            )
            .add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(
                    ca_key_id
                ),
                False,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(self._leaf_key.public_key()),
                False,
            )
            .sign(self.key, hashes.SHA256())
        )
        return certificate.public_bytes(serialization.Encoding.PEM), ends

    def server_context(self, host: str) -> ssl.SSLContext:
        """The TLS settings that end a guest's TLS for ``host``: HTTP/1.1 only."""
        now = datetime.datetime.now(datetime.timezone.utc)
        with self._lock:
            cached = self._contexts.get(host)
            if cached is not None and cached[1] - now > LEAF_RENEW:
                self._contexts.move_to_end(host)
                return cached[0]
            leaf_pem, ends = self.leaf(host)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.set_alpn_protocols(["http/1.1"])
            # ``ssl`` loads a certificate only from a file: one that only this process can
            # read, removed as soon as it is loaded.
            descriptor, path = tempfile.mkstemp(prefix="leaf-", suffix=".pem")
            try:
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(leaf_pem + self.cert_pem + self._leaf_key_pem)
                context.load_cert_chain(path)
            finally:
                os.unlink(path)
            self._contexts[host] = (context, ends)
            while len(self._contexts) > MAX_CACHED:
                self._contexts.popitem(last=False)
            return context
