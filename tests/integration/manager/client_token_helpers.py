# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared pieces of the client pairing and client token integration tests
(Blender add-on BA-MGR-2 to -8).

Not a test module. ``fresh_client_limiters`` empties the two in-memory
rate limiters of the pairing views (process singletons the database
rollback does not reset). ``pairing_clock`` freezes ``django.utils.timezone.now``
and the rate limiters' clock at one value the test moves by hand.
``paired_token`` makes a code and redeems it through the service.
"""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from workers.models import ClientKind
from workers.services import client_pairing

PAIRING_URL = '/api/client-pairing/'
REDEEM_URL = '/api/client-pairing/redeem/'
TOKENS_URL = '/api/client-tokens/'
ME_URL = '/api/client-tokens/me/'
PROJECTS_URL = '/api/projects/'
ASSETS_URL = '/api/assets/'
JOBS_URL = '/api/jobs/'
ANIMATIONS_URL = '/api/animations/'

DENIED = "Not allowed for a Blender connection."
INVALID_TOKEN = "Invalid or revoked token."


@pytest.fixture
def fresh_client_limiters():
    """Empty the code-making and redeem rate limiters before and after the test."""
    from workers.views import client_pairing as making, client_pairing_redeem as redeeming
    limiters = (making._code_rate_limiter, redeeming._redeem_rate_limiter)

    def _clear():
        for limiter in limiters:
            with limiter._lock:
                limiter._attempts.clear()

    _clear()
    yield redeeming._redeem_rate_limiter
    _clear()


class _Clock:
    """One frozen instant for the database clock and the rate limiters' clock."""

    def __init__(self):
        self.now = timezone.now().replace(microsecond=0)
        self.epoch = 1_000_000.0

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)
        self.epoch += seconds


@pytest.fixture
def pairing_clock(mocker):
    """Freeze ``timezone.now`` and ``workers.rate_limiter``'s ``time.time``; move with ``advance``."""
    from workers import rate_limiter
    frozen = _Clock()
    mocker.patch('django.utils.timezone.now', new=lambda: frozen.now)
    mocker.patch.object(rate_limiter, 'time', SimpleNamespace(time=lambda: frozen.epoch))
    return frozen


def redeem_body(code, **extra):
    """A Blender redeem body (``REDEEM_KEYS['blender']``) for ``code``."""
    body = {
        'code': code, 'computer_name': 'Studio PC', 'client_kind': 'blender',
        'client_version': '1.0.0', 'blender_version': '4.2.3',
    }
    body.update(extra)
    return body


def paired_token(user, name='Studio PC'):
    """``(token, row)``: a code of ``user`` redeemed through the pairing service."""
    code, _ = client_pairing.create_code(user, ClientKind.BLENDER)
    issued = client_pairing.redeem_code(
        code=client_pairing.normalize_code(code), client_kind=ClientKind.BLENDER,
        computer_name=name, client_version='1.0.0', host_version='4.2.3',
    )
    return issued.token, issued.row


def bearer(token):
    """An ``APIClient`` that sends ``Authorization: Bearer <token>``."""
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
    return client
