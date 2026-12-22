# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Pairing a Blender add-on through the real views and database (Blender
add-on BA-MGR-2, -3, -4; integration test 1).

A session login with CSRF enforced makes the code, an anonymous client
redeems it, and the token it gets lists projects. The 10-minute life and
the two rate-limit windows run on ``pairing_clock``, never on sleeps.
"""
import hashlib
import re
from datetime import timedelta
from urllib.parse import urlencode

import pytest
from django.contrib.auth import get_user_model
from django.utils.dateparse import parse_datetime
from rest_framework.test import APIClient

from shared.version import get_version
from workers.models import ClientPairingCode, ClientToken

from .client_token_helpers import PAIRING_URL, PROJECTS_URL, REDEEM_URL, bearer, redeem_body

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fresh_client_limiters', 'ready_runtime_state')]

# BA-MGR-2: 8 Crockford base32 characters (no I, L, O, U), shown as XXXX-XXXX.
DISPLAY_CODE = re.compile(r'^[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}$')
WRONG_CODE = 'ZZZZ-ZZZZ'  # the right shape; matches a made code once in 2**40
INVALID_CODE = {'detail': 'Invalid or expired code.'}
IP_A, IP_B = '198.51.100.7', '203.0.113.9'


def _make_code(client):
    resp = client.post(PAIRING_URL, format='json')
    assert resp.status_code == 201, resp.data
    return resp.data['code']


def _redeem(code, ip=IP_A, **extra):
    return APIClient().post(REDEEM_URL, redeem_body(code, **extra), format='json', REMOTE_ADDR=ip)


def test_pair_then_the_token_lists_projects(csrf_client, project, pairing_clock):
    """BA-MGR-2, -3, -4: code shape and 10-minute expiry; hashes only; token works; a used code is 403."""
    made = csrf_client.post(PAIRING_URL, format='json')
    assert made.status_code == 201, made.data
    code = made.data['code']
    assert DISPLAY_CODE.match(code)
    assert made.data['cert_fingerprint'] == 'ab' * 32
    assert parse_datetime(made.data['expires_at']) == pairing_clock.now + timedelta(minutes=10)
    plain = code.replace('-', '')
    stored = ClientPairingCode.objects.get()
    assert stored.code_hash == hashlib.sha256(b"sethlans-client-pairing\n" + plain.encode()).hexdigest()
    assert plain not in repr(list(ClientPairingCode.objects.values()))

    redeemed = _redeem(code.lower().replace('-', ' '))  # normalised like the enrollment key
    assert redeemed.status_code == 201, redeemed.data
    token = redeemed.data['token']
    row = ClientToken.objects.get()
    assert redeemed.data == {
        'token': token, 'token_id': row.pk, 'name': 'Studio PC', 'username': 'admin',
        'addon_version': get_version(),
    }
    assert token.startswith('sbt_')
    assert (row.key_hash, row.key_prefix) == (hashlib.sha256(token.encode()).hexdigest(), token[:12])
    assert (row.client_kind, row.client_version, row.host_version) == ('blender', '1.0.0', '4.2.3')
    assert token not in repr(list(ClientToken.objects.values()))

    listed = bearer(token).get(PROJECTS_URL)
    assert listed.status_code == 200
    assert [p['name'] for p in listed.data] == [project.name]

    again = _redeem(code)
    assert (again.status_code, again.data) == (403, INVALID_CODE)


def _set_inactive(user, clock):
    get_user_model().objects.filter(pk=user.pk).update(is_active=False)


@pytest.mark.parametrize('change, expected', [
    (lambda user, clock: clock.advance(599), 201),
    (lambda user, clock: clock.advance(600), 403),
    (_set_inactive, 403),
], ids=['last second of 10 minutes', 'expired at 10 minutes', 'user inactive'])
def test_a_code_lives_ten_minutes_for_an_active_user(csrf_client, admin_user, pairing_clock, change, expected):
    """BA-MGR-2: a code lives 10 minutes; BA-MGR-4 step 3: an inactive user's code is 403."""
    code = _make_code(csrf_client)
    change(admin_user, pairing_clock)
    resp = _redeem(code)
    assert resp.status_code == expected, resp.data
    if expected == 403:
        assert resp.data == INVALID_CODE


def test_a_new_code_voids_the_unused_one(csrf_client):
    """BA-MGR-2: one unused code per user and kind; making a code deletes the other."""
    first = _make_code(csrf_client)
    second = _make_code(csrf_client)
    assert ClientPairingCode.objects.filter(used_at__isnull=True).count() == 1
    assert _redeem(first).status_code == 403
    assert _redeem(second).status_code == 201


def test_the_21st_computer_is_409_and_the_code_stays_unused(csrf_client, admin_user):
    """BA-MGR-4 step 4: at 20 tokens the redeem is 409 and the code can be used after a revoke."""
    ClientToken.objects.bulk_create(
        ClientToken(user=admin_user, client_kind='blender', name=f'pc{i}', key_hash=f'{i:064x}',
                    key_prefix='sbt_', client_version='1.0.0', host_version='4.2.3')
        for i in range(20)
    )
    code = _make_code(csrf_client)
    full = _redeem(code)
    assert (full.status_code, full.data) == (
        409, {'detail': 'This account has 20 connected computers; revoke one first.'})
    ClientToken.objects.filter(name='pc0').delete()
    assert _redeem(code).status_code == 201


@pytest.mark.parametrize('body', [
    lambda code: redeem_body('I' + code[1:]),
    lambda code: redeem_body('L' + code[1:]),
    lambda code: redeem_body('O' + code[1:]),
    lambda code: redeem_body('U' + code[1:]),
    lambda code: redeem_body(code[:-1]),
    lambda code: redeem_body(code, token_name='x'),
    lambda code: redeem_body(code, client_kind='unreal'),
    lambda code: redeem_body(code, blender_version='4.2'),
    lambda code: redeem_body(code, computer_name='‮​'),
], ids=['I', 'L', 'O', 'U', '7 characters', 'unknown key', 'unknown kind', 'version x.y', 'name empty after clean'])
def test_a_shape_error_is_400_and_not_counted(csrf_client, fresh_client_limiters, body):
    """BA-MGR-2: I, L, O, U and other shapes refused; BA-MGR-4 step 2: 400, no failure recorded."""
    code = _make_code(csrf_client)
    resp = APIClient().post(REDEEM_URL, body(code), format='json', REMOTE_ADDR=IP_A)
    assert resp.status_code == 400, resp.data
    assert fresh_client_limiters._attempts == {}
    assert ClientPairingCode.objects.get().used_at is None


def test_ten_wrong_codes_from_one_ip_then_429_for_300_seconds(csrf_client, pairing_clock):
    """BA-MGR-4 step 1: 10 failures per IP in 300 s, then 429 before the code is looked at."""
    code = _make_code(csrf_client)
    for _ in range(10):
        assert _redeem(WRONG_CODE).status_code == 403
    blocked = _redeem(code)
    assert (blocked.status_code, blocked.data) == (429, {'detail': 'Too many attempts. Try again later.'})
    assert _redeem(WRONG_CODE, ip=IP_B).status_code == 403  # per IP
    pairing_clock.advance(299)
    assert _redeem(code).status_code == 429
    pairing_clock.advance(1)
    assert _redeem(code).status_code == 201


def test_one_ipv6_64_shares_the_redeem_budget(csrf_client, pairing_clock):
    """#591: ten wrong codes from one /64 refuse the next address there, not another /64."""
    code = _make_code(csrf_client)
    for n in range(10):
        assert _redeem(WRONG_CODE, ip=f'2001:db8:0:1::{n:x}').status_code == 403
    assert _redeem(code, ip='2001:db8:0:1::ff').status_code == 429
    assert _redeem(code, ip='2001:db8:0:2::1').status_code == 201


def test_the_eleventh_code_in_ten_minutes_is_429(csrf_client, pairing_clock):
    """BA-MGR-3: 10 codes per user per 10 minutes, then 429."""
    for _ in range(10):
        _make_code(csrf_client)
    over = csrf_client.post(PAIRING_URL, format='json')
    assert (over.status_code, over.data) == (429, {'detail': 'Too many codes; wait a few minutes.'})
    pairing_clock.advance(599)
    assert csrf_client.post(PAIRING_URL, format='json').status_code == 429
    pairing_clock.advance(1)
    _make_code(csrf_client)


def _form_post(client, url, body):
    return client.post(url, urlencode(body), content_type='application/x-www-form-urlencoded', REMOTE_ADDR=IP_A)


@pytest.mark.parametrize('send', [
    lambda session, code: _form_post(session, PAIRING_URL, {'client_kind': 'blender'}),
    lambda session, code: _form_post(APIClient(), REDEEM_URL, redeem_body(code)),
], ids=['make a code', 'redeem'])
def test_a_form_body_is_415_and_changes_nothing(csrf_client, fresh_client_limiters, send):
    """BA-MGR-3, -4: both pairing views read JSON only; a form body is 415, no code made or used.

    Guards the leak of a code through the POST section of a 500 report, which shows form fields.
    """
    code = _make_code(csrf_client)
    codes = list(ClientPairingCode.objects.values_list('pk', 'used_at'))
    resp = send(csrf_client, code)
    assert resp.status_code == 415, resp.data
    assert list(ClientPairingCode.objects.values_list('pk', 'used_at')) == codes
    assert not ClientToken.objects.exists()
    assert fresh_client_limiters._attempts == {}


def _no_certificate(client, state):
    state.cert_fingerprint = None


def _no_csrf_token(client, state):
    client.credentials()


@pytest.mark.parametrize('prepare, body, expected', [
    (_no_certificate, None, (503, {'detail': "The manager's certificate is not ready."})),
    (_no_csrf_token, None, (403, None)),
    (lambda client, state: None, {'client_kind': 'blender', 'x': 1}, (400, {'detail': 'Unknown keys: x.'})),
], ids=['no certificate fingerprint', 'no CSRF token', 'unknown key'])
def test_making_a_code_is_refused(csrf_client, ready_runtime_state, prepare, body, expected):
    """BA-MGR-3: 503 without the certificate, session CSRF needed, body only ``client_kind``; no code made."""
    prepare(csrf_client, ready_runtime_state)
    resp = csrf_client.post(PAIRING_URL, body, format='json')
    status, data = expected
    assert resp.status_code == status, resp.data
    if data is not None:
        assert resp.data == data
    assert not ClientPairingCode.objects.exists()
