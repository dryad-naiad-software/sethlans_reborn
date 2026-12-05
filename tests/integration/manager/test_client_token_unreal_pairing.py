# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Pairing an Unreal plugin through the real views and database (Unreal plugin
UP-MGR-1, -2, -6).

A session login with CSRF enforced makes the code, an anonymous client
redeems it. What the Blender tests already prove (code shape, expiry, rate
limits, the 20-token cap) is not repeated; only what the Unreal kind adds.
"""
import pytest
from rest_framework.test import APIClient

from workers.models import ClientKind, ClientPairingCode, ClientToken
from workers.services import client_pairing

from .client_token_helpers import PAIRING_URL, REDEEM_URL, bearer, redeem_body
from .unreal_helpers import BUILD

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fresh_client_limiters', 'ready_runtime_state')]

SHARE_URL = '/api/sethlans-share/'
INVALID_CODE = {'detail': 'Invalid or expired code.'}


def unreal_body(code, **extra):
    """An Unreal redeem body (``REDEEM_KEYS['unreal']``)."""
    body = {
        'code': code, 'computer_name': 'Artist PC', 'client_kind': 'unreal',
        'client_version': '1.0.0', 'unreal_version': BUILD,
    }
    body.update(extra)
    return body


def _make_code(client, kind):
    resp = client.post(PAIRING_URL, {'client_kind': kind}, format='json')
    assert resp.status_code == 201, resp.data
    return resp.data['code']


def _redeem(body):
    return APIClient().post(REDEEM_URL, body, format='json')


def test_an_unreal_code_redeems_for_an_unreal_token(csrf_client):
    """UP-MGR-1, -2, -6: the token's kind and ``host_version`` come from the code and ``unreal_version``."""
    code = _make_code(csrf_client, 'unreal')
    resp = _redeem(unreal_body(code))
    assert resp.status_code == 201, resp.data
    row = ClientToken.objects.get()
    assert (row.client_kind, row.host_version, row.name) == ('unreal', BUILD, 'Artist PC')
    assert bearer(resp.data['token']).get(SHARE_URL).status_code == 200


def _body_without_unreal_version(code):
    body = unreal_body(code)
    del body['unreal_version']
    return body


@pytest.mark.parametrize('make_body', [
    lambda code: unreal_body(code, blender_version='4.2.3'),
    _body_without_unreal_version,
    lambda code: unreal_body(code, unreal_version='5.8'),
    lambda code: unreal_body(code, unreal_version='5.8.4-' + '1' * 20),
], ids=['blender_version is an unknown key', 'unreal_version missing', 'not a build', 'changelist too long'])
def test_a_bad_unreal_redeem_body_is_400_and_keeps_the_code(csrf_client, make_body):
    """UP-MGR-2: the Unreal keys are exact; a shape error is 400 and the code stays unused."""
    code = _make_code(csrf_client, 'unreal')
    resp = _redeem(make_body(code))
    assert resp.status_code == 400, resp.data
    assert ClientToken.objects.count() == 0
    assert ClientPairingCode.objects.get().used_at is None


@pytest.mark.parametrize('code_kind, body', [
    ('blender', unreal_body),
    ('unreal', redeem_body),
], ids=['blender code, Unreal redeem', 'Unreal code, Blender redeem'])
def test_a_code_redeems_only_as_its_own_kind(csrf_client, code_kind, body):
    """UP-MGR-1: the code is bound to its kind; the other kind's redeem is 403 and makes no token."""
    code = _make_code(csrf_client, code_kind)
    resp = _redeem(body(code))
    assert (resp.status_code, resp.data) == (403, INVALID_CODE)
    assert ClientToken.objects.count() == 0


def test_an_unreal_code_does_not_void_the_blender_code(csrf_client):
    """UP-MGR-1: making an Unreal code never voids the user's unused Blender code."""
    blender = _make_code(csrf_client, 'blender')
    unreal = _make_code(csrf_client, 'unreal')
    assert ClientPairingCode.objects.filter(used_at__isnull=True).count() == 2
    assert _redeem(redeem_body(blender)).status_code == 201
    assert _redeem(unreal_body(unreal)).status_code == 201


def test_a_revoked_unreal_token_is_401_with_bearer(admin_user):
    """UP-MGR-3, -5, -6: a revoked token is 401 + ``WWW-Authenticate: Bearer`` on the two new Unreal views."""
    code, _ = client_pairing.create_code(admin_user, ClientKind.UNREAL)
    issued = client_pairing.redeem_code(
        code=client_pairing.normalize_code(code), client_kind=ClientKind.UNREAL,
        computer_name='Artist PC', client_version='1.0.0', host_version=BUILD,
    )
    client = bearer(issued.token)
    assert client.get(SHARE_URL).status_code == 200
    issued.row.delete()
    for call in (lambda: client.post('/api/sequence-submissions/', {}, format='json'), lambda: client.get(SHARE_URL)):
        resp = call()
        assert resp.status_code == 401, resp.data
        assert resp['WWW-Authenticate'] == 'Bearer'
