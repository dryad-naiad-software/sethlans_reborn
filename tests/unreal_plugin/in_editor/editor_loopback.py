# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A TLS listener on loopback that completes the handshake, notes the first request bytes and never answers (test
22's editor-exit run: the child must wait in its read, up to ``READ_TIMEOUT``, not fail at the 10 s connect limit)."""
import datetime
import hashlib
import ipaddress
import socket
import ssl
import threading
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

HANDSHAKE_SECONDS = 10
ACCEPT_SLICE = 0.5


def self_signed(folder) -> tuple:
    """``(cert path, key path, SHA-256 of the DER certificate)`` of a fresh EC certificate for 127.0.0.1."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                                                        x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False)
            .sign(key, hashes.SHA256()))
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    cert_path, key_path = folder / "cert.pem", folder / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return cert_path, key_path, hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


class Listener:
    """``with Listener(folder) as listener``: ``url``, ``fingerprint`` and ``got_request`` (set when a client sent its
    first bytes after the handshake). Connections are held open until the block ends."""

    def __init__(self, folder):
        cert, key, self.fingerprint = self_signed(folder)
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._context.load_cert_chain(cert, key)
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self._sock.settimeout(ACCEPT_SLICE)
        self.url = f"https://127.0.0.1:{self._sock.getsockname()[1]}"
        self.got_request = threading.Event()
        self._stop = threading.Event()
        self._held = []
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._serve, name="sethlans-loopback", daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(30)
        with self._lock:
            held, self._held = self._held, []
        for conn in held:
            conn.close()
        self._sock.close()

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self._hold(conn)

    def _hold(self, conn):
        conn.settimeout(HANDSHAKE_SECONDS)
        tls = None
        try:
            tls = self._context.wrap_socket(conn, server_side=True)  # detaches ``conn``
            first = tls.recv(1)
        except (OSError, ssl.SSLError):
            (tls or conn).close()
            return
        with self._lock:
            self._held.append(tls)
        if first:
            self.got_request.set()
