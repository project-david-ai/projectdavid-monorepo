"""Unit tests for operator internal TLS trust store and bridge enforcement."""

from __future__ import annotations

import datetime
import ipaddress
import ssl
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from src.api.entities_api.clients.managed_billing_bridge import ManagedBillingBridge
from src.api.entities_api.clients.platform_tool_billing_bridge import (
    PlatformToolBillingBridge,
)
from src.api.entities_api.clients.vector_storage_bridge import (
    StorageBridgeUnavailable,
    VectorStorageBridge,
)
from src.api.entities_api.utilities.trust_store import (
    INTERNAL_TLS_CA_ENV,
    internal_trust_store,
)


def _generate_ca_and_leaf(
    tmp_path: Path,
    *,
    dns_name: str = "localhost",
    not_before_delta_days: int = -1,
    not_after_delta_days: int = 7,
) -> tuple[Path, Path, Path]:
    now = datetime.datetime.now(datetime.timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_subject = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Test Internal CA")]
    )
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_subject)
        .issuer_name(ca_subject)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now + datetime.timedelta(days=-30))
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf_subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, dns_name)])
    san = [x509.DNSName(dns_name)]
    if dns_name == "localhost":
        san.append(x509.IPAddress(ipaddress.ip_address("127.0.0.1")))
    leaf_cert = (
        x509.CertificateBuilder()
        .subject_name(leaf_subject)
        .issuer_name(ca_subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now + datetime.timedelta(days=not_before_delta_days))
        .not_valid_after(now + datetime.timedelta(days=not_after_delta_days))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    ca_path = tmp_path / f"ca-{dns_name}.pem"
    cert_path = tmp_path / f"cert-{dns_name}.pem"
    key_path = tmp_path / f"key-{dns_name}.pem"
    ca_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    cert_path.write_bytes(leaf_cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        leaf_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return ca_path, cert_path, key_path


class _OkHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format, *args):
        return


def _start_tls_server(cert_path: Path, key_path: Path):
    server = HTTPServer(("127.0.0.1", 0), _OkHandler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def test_internal_trust_store_fails_closed_on_invalid_ca_file(monkeypatch, tmp_path):
    monkeypatch.setenv(INTERNAL_TLS_CA_ENV, "relative/ca.pem")
    with pytest.raises(ValueError, match="absolute path"):
        internal_trust_store()

    monkeypatch.setenv(INTERNAL_TLS_CA_ENV, str(tmp_path / "missing.pem"))
    with pytest.raises(ValueError, match="absolute path"):
        internal_trust_store()

    empty = tmp_path / "empty.pem"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv(INTERNAL_TLS_CA_ENV, str(empty))
    with pytest.raises(ValueError, match="empty"):
        internal_trust_store()

    bad = tmp_path / "bad.pem"
    bad.write_text("not a pem certificate", encoding="utf-8")
    monkeypatch.setenv(INTERNAL_TLS_CA_ENV, str(bad))
    with pytest.raises(ValueError, match="valid PEM"):
        internal_trust_store()


def test_internal_trust_store_verifies_chain_hostname_and_expiry(monkeypatch, tmp_path):
    ca_path, cert_path, key_path = _generate_ca_and_leaf(tmp_path)
    server, port = _start_tls_server(cert_path, key_path)
    try:
        # Untrusted self-signed cert fails when INTERNAL_TLS_CA_FILE is unset.
        monkeypatch.delenv(INTERNAL_TLS_CA_ENV, raising=False)
        with pytest.raises(httpx.ConnectError):
            with httpx.Client(verify=internal_trust_store(), trust_env=False) as client:
                client.get(f"https://127.0.0.1:{port}/")

        # Valid cert signed by configured internal CA succeeds.
        monkeypatch.setenv(INTERNAL_TLS_CA_ENV, str(ca_path))
        ctx = internal_trust_store()
        assert ctx.verify_mode == ssl.CERT_REQUIRED
        assert ctx.check_hostname is True
        with httpx.Client(verify=ctx, trust_env=False) as client:
            assert client.get(f"https://127.0.0.1:{port}/").status_code == 200
    finally:
        server.shutdown()
        server.server_close()

    # Wrong hostname fails even with trusted CA.
    bad_host_dir = tmp_path / "wrong-host"
    bad_host_dir.mkdir()
    ca2, cert2, key2 = _generate_ca_and_leaf(bad_host_dir, dns_name="other.example")
    server2, port2 = _start_tls_server(cert2, key2)
    try:
        monkeypatch.setenv(INTERNAL_TLS_CA_ENV, str(ca2))
        with pytest.raises(httpx.ConnectError):
            with httpx.Client(verify=internal_trust_store(), trust_env=False) as client:
                client.get(f"https://127.0.0.1:{port2}/")
    finally:
        server2.shutdown()
        server2.server_close()

    # Expired cert fails even with trusted CA.
    expired_dir = tmp_path / "expired"
    expired_dir.mkdir()
    ca3, cert3, key3 = _generate_ca_and_leaf(
        expired_dir, not_before_delta_days=-10, not_after_delta_days=-1
    )
    server3, port3 = _start_tls_server(cert3, key3)
    try:
        monkeypatch.setenv(INTERNAL_TLS_CA_ENV, str(ca3))
        with pytest.raises(httpx.ConnectError):
            with httpx.Client(verify=internal_trust_store(), trust_env=False) as client:
                client.get(f"https://127.0.0.1:{port3}/")
    finally:
        server3.shutdown()
        server3.server_close()


def test_all_three_bridges_fail_closed_on_invalid_ca_file(monkeypatch, tmp_path):
    s1 = tmp_path / "s1"
    s2 = tmp_path / "s2"
    s3 = tmp_path / "s3"
    s1.write_text("a" * 64, encoding="utf-8")
    s2.write_text("b" * 64, encoding="utf-8")
    s3.write_text("c" * 64, encoding="utf-8")
    monkeypatch.setenv(INTERNAL_TLS_CA_ENV, str(tmp_path / "missing.pem"))

    monkeypatch.setenv("MANAGED_BILLING_TRANSPORT_ENABLED", "true")
    monkeypatch.setenv("MANAGED_BILLING_BRIDGE_URL", "https://portal.invalid")
    monkeypatch.setenv("MANAGED_BILLING_BRIDGE_SECRET_FILE", str(s1))
    with pytest.raises(RuntimeError, match="Managed billing unavailable"):
        ManagedBillingBridge.load()

    monkeypatch.setenv("VECTOR_STORAGE_BILLING_TRANSPORT", "1")
    monkeypatch.setenv("VECTOR_STORAGE_BRIDGE_URL", "https://portal.invalid")
    monkeypatch.setenv("VECTOR_STORAGE_BRIDGE_SECRET_FILE", str(s2))
    with pytest.raises(StorageBridgeUnavailable):
        VectorStorageBridge.load()

    monkeypatch.setenv("PLATFORM_TOOL_BILLING_TRANSPORT_ENABLED", "true")
    monkeypatch.setenv("PLATFORM_TOOL_BILLING_BRIDGE_URL", "https://portal.invalid")
    monkeypatch.setenv("PLATFORM_TOOL_BILLING_BRIDGE_SECRET_FILE", str(s3))
    with pytest.raises(RuntimeError, match="Platform tool billing unavailable"):
        PlatformToolBillingBridge.load()
