# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Helpers for the enrollment tests (WM-ID-2, WM-ID-3): one machine is one hostname.

``enroll_body`` builds a proof v2 body; ``enroll`` posts it; ``Machine`` remembers
the token a machine was given, so its next enrollment sends the token proof like a
real worker; ``unwrap_reply_token`` opens a wrapped answer; ``_enroll_env`` is the
autouse fixture of the enrollment test files; ``first_enrollment`` and ``snapshot``
read the rows back.
"""

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from tests.unit.manager._enroll_body import enroll_body as _build_enroll_body
from tests.unit.manager._enroll_body import machine_id_for
from workers import enrollment_key
from workers.models import Worker
from workers.services.machine_ids import hash_machine_id

from .conftest import TEST_ENROLLMENT_KEY_CANONICAL, reply_token

ENROLL_URL = '/api/enroll/'
ALREADY = ('This worker is already enrolled. To enroll it again, use "Make it join again" or "Remove" in the "..." menu '
           'of the machine on the Machines page.')


def enroll_body(key=TEST_ENROLLMENT_KEY_CANONICAL, hostname='integration-host', nonce=None, **proof_fields):
    """A ``POST /api/enroll/`` body for *key* in the proof v2 shape (WM-ID-2).

    The key itself is not in the body; ``proof`` is the manager's own
    ``compute_proof`` over the normalized key, so a wrong *key* gives a
    well-formed but wrong proof (403).  ``proof_fields`` (``machine_id``, ``name``,
    ``issued_at``, ``seq``, ``token``) go to :func:`tests.unit.manager._enroll_body.enroll_body`.
    """
    return _build_enroll_body(hostname, enrollment_key.normalize(key), nonce, **proof_fields)


def unwrap_reply_token(envelope, old_token, key=TEST_ENROLLMENT_KEY_CANONICAL) -> str:
    """The new API token of a re-enrollment answer that carries ``token_wrapped`` (WM-ID-3).

    The envelope's plaintext is ``inner_nonce hex + inner hex``: the new token under
    the old token's subkey, bound to the request nonce and the manager id.  Raises
    ``InvalidTag`` unless *old_token* is the key.
    """
    assert envelope['payload']['token_wrapped'] is True
    wrapped = reply_token(envelope, key)
    subkey = enrollment_key.derive_retok_subkey(old_token)
    payload = envelope['payload']
    aad = (payload['nonce'] + '\n' + payload['manager_id']).encode('utf-8')
    return AESGCM(subkey).decrypt(bytes.fromhex(wrapped[:24]), bytes.fromhex(wrapped[24:]), aad).decode('ascii')


@pytest.fixture(autouse=True)
def _enroll_env(seeded_enrollment_key, ready_runtime_state, reset_enroll_module_state, default_version):
    """Everything ``POST /api/enroll/`` needs."""


def first_enrollment(hostname='render-01', **fields):
    """Enroll a new machine and return ``(machine, worker row)``."""
    machine = Machine(hostname)
    assert machine.enroll(**fields).status_code == 200
    return machine, Worker.objects.get(machine_id_hash=hash_machine_id(machine.machine_id))


def snapshot(worker):
    """The row's state an enrollment must not change when it is refused (and its tokens)."""
    row = Worker.objects.get(pk=worker.pk)
    return (row.approval, row.name, row.hostname, row.enroll_ip, row.disabled_at, row.accepted_at,
            row.user_id, row.machine_id_hash,
            list(Token.objects.filter(user_id=row.user_id).values_list('key', flat=True)))


def enroll(hostname, **fields):
    """POST an enrollment for *hostname*; ``fields`` are ``enroll_body`` keywords, ``http`` the request extras."""
    http = fields.pop('http', {})
    return APIClient().post(ENROLL_URL, enroll_body(hostname=hostname, **fields), format='json', **http)


class Machine:
    """A computer that enrolls again and again, holding the token of its last enrollment."""

    def __init__(self, hostname, machine_id=None):
        self.hostname = hostname
        self.machine_id = machine_id or machine_id_for(hostname)
        self.token = None

    def enroll(self, proof=True, **fields):
        """Enroll with the token proof when this machine holds a token (unless ``proof`` is false)."""
        token = self.token if proof else None
        response = enroll(self.hostname, machine_id=self.machine_id, token=token, **fields)
        if response.status_code == 200:
            body = response.json()
            self.token = unwrap_reply_token(body, token) if body['payload']['token_wrapped'] else reply_token(body)
        return response
