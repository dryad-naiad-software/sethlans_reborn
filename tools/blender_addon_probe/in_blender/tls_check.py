# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The add-on's pinned HTTPS request, run in Blender's Python (chunk 0, item 1; BA-NET-3, BA-NET-4).

Standard library only, as the add-on's ``core/tls_client.py`` will be: an
``ssl.SSLContext(PROTOCOL_TLS_CLIENT)`` with no CA check and TLS 1.2 as the
floor, ``http.client.HTTPSConnection``, ``connect()``, the peer
certificate's SHA-256 compared with ``hmac.compare_digest`` before any byte
of the request is sent.
"""

import hashlib
import hmac
import http.client
import ssl
import sys


def environment():
    """Python and OpenSSL versions, and the standard-library names the add-on uses."""
    return {
        "python": sys.version.split()[0],
        "openssl": ssl.OPENSSL_VERSION,
        "has_tls_client": hasattr(ssl, "PROTOCOL_TLS_CLIENT"),
        "has_tls12": hasattr(ssl, "TLSVersion") and hasattr(ssl.TLSVersion, "TLSv1_2"),
        "has_https_connection": hasattr(http.client, "HTTPSConnection"),
        "has_getpeercert": hasattr(ssl.SSLSocket, "getpeercert"),
    }


def context():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def pinned_get(host, port, pin, path="/probe", timeout=10):
    """Connect, compare the pin, then send ``GET path``; return what happened."""
    conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=context())
    result = {"host": host}
    try:
        conn.connect()
        der = conn.sock.getpeercert(binary_form=True)
        seen = hashlib.sha256(der).hexdigest()
        result.update(fingerprint=seen, tls=conn.sock.version(), cipher=conn.sock.cipher()[0])
        if not hmac.compare_digest(seen, pin):
            result.update(pinned=False, sent=False)
            return result
        conn.request("GET", path)
        answer = conn.getresponse()
        body = answer.read(1024)
        result.update(pinned=True, sent=True, status=answer.status, body=body.decode("ascii", "replace"))
        return result
    except (OSError, http.client.HTTPException) as exc:
        result.update(error="%s: %s" % (type(exc).__name__, exc))
        return result
    finally:
        conn.close()


def run(port, fingerprint):
    """The pinned GET by IP and by host name, and one with a wrong pin (must send nothing)."""
    wrong = "0" * 64
    return {
        "by_ip": pinned_get("127.0.0.1", port, fingerprint),
        "by_name": pinned_get("localhost", port, fingerprint),
        "wrong_pin": pinned_get("127.0.0.1", port, wrong),
    }
