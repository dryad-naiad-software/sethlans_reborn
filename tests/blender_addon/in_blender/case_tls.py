# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Spec test 22 in real Blender: the add-on's pinned TLS client in Blender's Python (BA-NET-3, BA-NET-4).

The runner serves a loopback HTTPS "manager" with a self-signed certificate
and afterwards checks that only the pinned GET reached it::

    blender --background --factory-startup --online-mode --python-exit-code 3 --python case_tls.py --
            <result.json> <manager url> <certificate sha256>
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from harness import CASES, args, enable, expect, module  # noqa: E402

ARGS = args()
URL, FINGERPRINT = ARGS[1], ARGS[2]
TOKEN = "sbt_" + "t" * 43
enable()
api, errors = module("core.api"), module("core.errors")
pairing, tls_client = module("core.pairing"), module("core.tls_client")


@CASES.case
def fingerprint_fetched():
    """BA-NET-3: the fetched fingerprint is the server certificate's SHA-256."""
    found = tls_client.fetch_fingerprint(*pairing.host_port(URL))
    expect(found == FINGERPRINT, f"{found} is not {FINGERPRINT}")


@CASES.case
def pinned_get():
    """BA-NET-4: a pinned GET to the self-signed loopback server succeeds."""
    answer = api.Client(URL, FINGERPRINT, TOKEN).me()
    expect(isinstance(answer, dict) and answer.get("username") == "admin", f"answer: {answer}")


@CASES.case
def wrong_pin_fails():
    """BA-NET-4: with a wrong pin the request fails with the certificate-changed text (the runner checks nothing was sent)."""
    try:
        api.Client(URL, "0" * 64, TOKEN).me()
    except errors.CertificateChanged as exc:
        expect(exc.text == errors.CERT_CHANGED_TEXT, exc.text)
        return
    raise AssertionError("no CertificateChanged")


CASES.run(ARGS[0])
