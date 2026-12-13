# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Test helper: a ``POST /api/enroll/`` body in the proof v2 shape (WM-ID-2, WM-ID-3).

``{"hostname", "nonce", "proof", "machine_id", "name", "issued_at"}`` plus
``name_request_seq`` and ``token_proof`` when asked for, with a fresh 32-hex
nonce and the proofs made by the manager's own ``enrollment_key``.  The default
machine id is made from the hostname, so one hostname is one machine.
"""

import secrets
import time
import uuid

from workers import enrollment_key

KEY = "4F9XK2PBQ7M3N8RT"
OTHER_KEY = "00000000000000PP"   # valid shape, not the manager's key


def machine_id_for(hostname):
    """A stable canonical machine id for *hostname*: the same hostname is the same machine."""
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, hostname))


def enroll_body(hostname, key=KEY, nonce=None, proof_hostname=None, *, machine_id=None, name="", issued_at=None,
                seq=None, token=None):
    """The body a worker holding *key* sends; ``proof_hostname`` signs another name than the one sent.

    ``token`` adds the token proof of a worker that holds that token; ``seq`` adds ``name_request_seq``.
    """
    nonce = nonce or secrets.token_hex(16)
    machine_id = machine_id or machine_id_for(hostname)
    issued_at = int(time.time()) if issued_at is None else issued_at
    message = enrollment_key.proof_message(nonce, proof_hostname or hostname, machine_id, name, issued_at, seq)
    body = {
        "hostname": hostname, "nonce": nonce, "proof": enrollment_key.compute_proof(key, message),
        "machine_id": machine_id, "name": name, "issued_at": issued_at,
    }
    if seq is not None:
        body["name_request_seq"] = seq
    if token is not None:
        body["token_proof"] = enrollment_key.compute_token_proof(token, message)
    return body
