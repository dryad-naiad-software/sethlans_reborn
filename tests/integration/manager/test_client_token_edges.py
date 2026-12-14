# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Edge paths of client tokens and pairing redeems (Blender add-on BA-MGR-4, -5)
that the integration tests cannot reach on their own: a write skipped
without a query, a database error on the last-use write, a code that
expires or a cap that fills while a redeem runs, and the 500 report of a
failed redeem. Each runs the service or view on its own with the clock,
the lock step or the database error injected.
"""
import os
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.db import IntegrityError, OperationalError
from django.db.models.query import QuerySet
from django.utils import timezone
from django.views.debug import ExceptionReporter, SafeExceptionReporterFilter
from rest_framework.test import APIRequestFactory

from workers import client_token_auth
from workers.models import ClientKind, ClientPairingCode, ClientToken
from workers.services import client_pairing
from workers.views import client_pairing_redeem

pytestmark = pytest.mark.django_db

CODE = 'ABCD2345'
TOKEN_BODY = 'k7Qx' * 10 + 'k7Q'  # the length of token_urlsafe(32)
TOKEN = client_pairing.TOKEN_PREFIX + TOKEN_BODY
NOW = timezone.now().replace(microsecond=0)
CLEANSED = SafeExceptionReporterFilter.cleansed_substitute


def _token_row(user, token=TOKEN, name='Studio PC', **fields):
    return ClientToken.objects.create(
        user=user, client_kind=ClientKind.BLENDER, name=name, key_hash=client_pairing.hash_token(token),
        key_prefix=token[:12], client_version='1.0.0', host_version='4.2.3', **fields,
    )


def _code_row(user, expires_at=None):
    """A code row; ``expires_at`` defaults to the real clock at call time, not import time (#512)."""
    if expires_at is None:
        expires_at = timezone.now() + client_pairing.CODE_LIFETIME
    return ClientPairingCode.objects.create(
        user=user, client_kind=ClientKind.BLENDER, code_hash=client_pairing.hash_code(CODE), expires_at=expires_at,
    )


def _redeem(name='Laptop'):
    return client_pairing.redeem_code(
        code=CODE, client_kind=ClientKind.BLENDER, computer_name=name, client_version='1.0.0', host_version='4.2.3',
    )


@pytest.mark.parametrize('age', [0, 60], ids=['just used', 'used 60 s ago'])
def test_a_recent_last_use_makes_no_query(mocker, django_assert_num_queries, age):
    """BA-MGR-5: last use is written at most once a minute; a newer ``last_used_at`` answers with no query."""
    mocker.patch.object(client_token_auth, 'timezone', SimpleNamespace(now=lambda: NOW))
    token = ClientToken(pk=7, client_kind=ClientKind.BLENDER, last_used_at=NOW - timedelta(seconds=age))
    with django_assert_num_queries(0):
        client_token_auth._note_use(token, request=None)


def test_a_locked_database_on_the_last_use_write_still_authenticates(admin_user, mocker):
    """BA-MGR-5: an ``OperationalError`` from the last-use UPDATE is a WARNING, never a 401 or 500."""
    row = _token_row(admin_user)
    mocker.patch.object(QuerySet, 'update', side_effect=OperationalError('database is locked'))
    logger = mocker.patch.object(client_token_auth, 'logger')
    request = APIRequestFactory().get('/api/projects/', HTTP_AUTHORIZATION=f'Bearer {TOKEN}')

    user, auth = client_token_auth.ClientTokenAuthentication().authenticate(request)

    assert (user.pk, auth.pk) == (admin_user.pk, row.pk)
    logger.warning.assert_called_once()
    assert logger.warning.call_args.args[1:] == (row.pk, 'OperationalError')
    assert TOKEN not in repr(logger.mock_calls)


def test_a_code_that_expires_before_the_update_makes_no_token(admin_user, mocker):
    """BA-MGR-4 step 5: the conditional update also needs ``expires_at > now``; a code that expires in between is refused."""
    _code_row(admin_user, expires_at=NOW + client_pairing.CODE_LIFETIME)  # relative to the patched clock below
    clock = mocker.patch.object(client_pairing, 'timezone')
    clock.now.side_effect = [NOW + timedelta(seconds=599), NOW + timedelta(seconds=600)]  # lookup, then update

    with pytest.raises(client_pairing.InvalidCode):
        _redeem()

    assert clock.now.call_count == 2
    assert not ClientToken.objects.exists()
    assert ClientPairingCode.objects.get().used_at is None


def test_a_token_made_while_the_redeem_waits_is_counted(admin_user, mocker):
    """BA-MGR-4 steps 4-5: the cap is counted again under the user's lock; over it, the code stays unused.

    BA-MGR-2, -4: the user's row is locked before the code is marked used, the order of ``create_code``
    (user, then code), so a create and a redeem of one user cannot deadlock on PostgreSQL or MySQL.
    """
    ClientToken.objects.bulk_create(
        ClientToken(user=admin_user, client_kind=ClientKind.BLENDER, name=f'pc{i}', key_hash=f'{i:064x}',
                    key_prefix='sbt_', client_version='1.0.0', host_version='4.2.3')
        for i in range(client_pairing.MAX_TOKENS_PER_USER - 1)
    )
    _code_row(admin_user)

    def _another_redeem_wins(user_id):  # the 20th token lands after the fast-path count
        assert ClientPairingCode.objects.get().used_at is None, "the code was marked used before the user lock"
        _token_row(admin_user, token=TOKEN, name='Other PC')

    lock = mocker.patch.object(client_pairing, '_lock_user', side_effect=_another_redeem_wins)

    with pytest.raises(client_pairing.TooManyComputers):
        _redeem(name='Laptop')

    lock.assert_called_once_with(admin_user.pk)
    assert not ClientToken.objects.filter(name='Laptop').exists()
    assert ClientPairingCode.objects.get().used_at is None


def _frame_vars(report, function):
    """The report's variables of the first frame of ``function``, as ``{name: shown value}``."""
    frame = next(f for f in report['frames'] if f['function'] == function)
    return dict(frame['vars'])


def test_a_500_report_of_a_redeem_shows_no_code_or_token(admin_user, mocker):
    """BA-MGR-4: the code and token are never shown; ``@sensitive_variables`` hides them in a 500 report."""
    _code_row(admin_user)
    _token_row(admin_user)  # holds the hash the new token will have: a real IntegrityError in ``_new_token``
    mocker.patch.object(client_pairing.secrets, 'token_urlsafe', return_value=TOKEN_BODY)
    mocker.patch.object(client_pairing_redeem, '_redeem_rate_limiter', Mock(is_rate_limited=Mock(return_value=False)))
    body = {'code': 'ABCD-2345', 'computer_name': 'Laptop', 'client_kind': 'blender',
            'client_version': '1.0.0', 'blender_version': '4.2.3'}
    request = APIRequestFactory().post('/api/client-pairing/redeem/', body, format='json')

    with pytest.raises(IntegrityError) as failed:
        client_pairing_redeem.client_pairing_redeem_view(request)
    report = ExceptionReporter(request, failed.type, failed.value, failed.tb).get_traceback_data()
    report['frames'] = [f for f in report['frames'] if os.path.normcase(f['filename']) != os.path.normcase(__file__)]

    shown = {
        'client_pairing_redeem_view': ('body', 'data'),
        'redeem_code': ('code',),
        '_new_token': ('token',),
    }
    for function, names in shown.items():
        frame_vars = _frame_vars(report, function)
        assert {name: frame_vars[name] for name in names} == {name: repr(CLEANSED) for name in names}, function
    text = repr(report)  # every product frame, the exception chain and the request
    leaked = [secret for secret in (TOKEN_BODY, CODE, 'ABCD-2345') if secret in text]
    assert leaked == []
