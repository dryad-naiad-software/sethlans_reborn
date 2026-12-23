# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A large body is read only for a sender with credentials (issue #270).

The check of ``upload_auth`` against real accounts, tokens and sessions, then
the same gate inside a real Waitress listener.
"""

import json
import socket
from unittest import mock

import pytest
from django.conf import settings as django_settings
from django.contrib.sessions.models import Session
from django.db import connection
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from sethlans_manager import body_limits, upload_auth
from sethlans_manager.upload_accepted import AcceptedCredentials
from sethlans_manager.upload_refusals import LookupBudget
from workers.models import Account, ClientKind, ClientToken, Worker
from workers.services import client_pairing

from .accounts.helpers import make_user
from .client_token_helpers import paired_token
from .test_waitress_body_limits import (  # noqa: F401 - ``serve`` is a fixture
    CEILING, EXPECT, LARGE, _head, _post_streamed, _post_with_length, _read_all, _statuses, serve,
)

ASSETS = '/api/assets/'
OUTPUT = '/api/jobs/7/upload_output/'
SUBMISSIONS = '/api/sequence-submissions/'


@pytest.fixture(autouse=True)
def _ample_budget(monkeypatch):
    """A slow first query must not use up the lookup time (``test_upload_refusals.py``, #270)."""
    monkeypatch.setattr(upload_auth, 'budget', LookupBudget(seconds=60))
    monkeypatch.setattr(upload_auth, 'accepted', AcceptedCredentials())


def _unreal_token(user):
    code, _ = client_pairing.create_code(user, ClientKind.UNREAL)
    return client_pairing.redeem_code(
        code=client_pairing.normalize_code(code), client_kind=ClientKind.UNREAL,
        computer_name='Edit PC', client_version='1.0.0', host_version='5.8.4-58902052',
    ).token


def _session_headers(user, csrf=True):
    client = APIClient()
    client.force_login(user)
    headers = {'COOKIE': f'{django_settings.SESSION_COOKIE_NAME}={client.session.session_key}'}
    if csrf:
        headers['X_CSRFTOKEN'] = 'x' * 32
    return headers


def _status(path, headers):
    error, lookup = upload_auth.judge_headers(path, headers)
    if lookup is not None:
        from django.db import close_old_connections as close

        # Django's close would end this thread's connection inside the test's transaction
        # (any database but in-memory SQLite). Imported here to keep a test's own patch of it.
        with mock.patch('django.db.close_old_connections', lambda: connection.in_atomic_block or close()):
            error = upload_auth.run_lookup(lookup)
    return None if error is None else error.code


def _worker_headers():
    user = make_user('worker_gate', account=False)
    Worker.objects.create(hostname='gate', user=user)
    return {'AUTHORIZATION': f'Token {Token.objects.create(user=user).key}'}


class TestSession:
    @pytest.mark.django_db
    @pytest.mark.parametrize('path, csrf, expected', [
        (ASSETS, True, None),
        (SUBMISSIONS, True, None),
        (ASSETS, False, 403),
        (OUTPUT, True, 401),  # workers only (#270)
    ])
    def test_a_persons_session(self, path, csrf, expected):
        assert _status(path, _session_headers(make_user('ann'), csrf=csrf)) == expected

    @pytest.mark.django_db
    def test_must_change_password(self):
        """#270: the forced password change stops the upload at the headers too."""
        user = make_user('ann')
        headers = _session_headers(user)
        Account.objects.filter(user=user).update(must_change_password=True)
        assert _status(ASSETS, headers) == 403

    @pytest.mark.django_db
    @pytest.mark.parametrize('end', ['unknown_key', 'deactivated', 'password_changed'])
    def test_a_session_that_is_no_longer_good(self, end):
        """#270: a made-up or ended session is refused."""
        user = make_user('ann')
        headers = _session_headers(user)
        if end == 'unknown_key':
            headers['COOKIE'] = f'{django_settings.SESSION_COOKIE_NAME}=nosuchsession'
        elif end == 'deactivated':
            user.is_active = False
            user.save()
        else:
            user.set_password('another-long-password-1')
            user.save()
        sessions = Session.objects.filter(session_key=headers['COOKIE'].split('=')[1])
        existed = sessions.count()
        assert _status(ASSETS, headers) == 401
        # The gate reads only, it never flushes (#270).
        assert sessions.count() == existed

    @pytest.mark.django_db
    def test_fallback_secret_key_accepted_without_cycling(self, settings):
        """#270: a session signed with a fallback key passes and keeps its key."""
        headers = _session_headers(make_user('ann'))
        settings.SECRET_KEY_FALLBACKS = [settings.SECRET_KEY]
        settings.SECRET_KEY = 'a-new-secret-key-' * 4
        assert _status(ASSETS, headers) is None
        assert Session.objects.filter(session_key=headers['COOKIE'].split('=')[1]).exists()

    @pytest.mark.django_db
    @pytest.mark.parametrize('path', ['/api/jobs/7/frames/', '/api/jobs/7/sound-result/'])
    def test_a_person_cannot_send_frames_or_sound(self, path):
        """#270: those paths take a worker's token only."""
        user = make_user('ann')
        assert _status(path, _session_headers(user)) == 401
        assert _status(path, {'AUTHORIZATION': f'Token {Token.objects.create(user=user).key}'}) == 401
        assert _status(path, {'AUTHORIZATION': f'Bearer {paired_token(user)[0]}'}) == 401


@pytest.mark.django_db
class TestTokens:
    @pytest.mark.parametrize('path, expected', [(OUTPUT, None), (ASSETS, 403), (SUBMISSIONS, 403)])
    def test_worker_token(self, path, expected):
        assert _status(path, _worker_headers()) == expected

    def test_token_of_a_person_is_not_a_workers(self):
        token = Token.objects.create(user=make_user('ann'))
        assert _status(OUTPUT, {'AUTHORIZATION': f'Token {token.key}'}) == 401

    @pytest.mark.parametrize('path, expected', [(ASSETS, None), (SUBMISSIONS, 403), (OUTPUT, 401)])
    def test_blender_client_token(self, path, expected):
        token, _ = paired_token(make_user('ann'))
        assert _status(path, {'AUTHORIZATION': f'Bearer {token}'}) == expected

    @pytest.mark.parametrize('path, expected', [(ASSETS, None), (SUBMISSIONS, None), (OUTPUT, 401)])
    def test_unreal_client_token(self, path, expected):
        token = _unreal_token(make_user('ann', may_send_unreal=True))
        assert _status(path, {'AUTHORIZATION': f'Bearer {token}'}) == expected

    def test_an_accepted_client_token_is_accepted_for_its_scope_only(self):
        """#592: remembered for scenes, the token still earns a 403 for sequences."""
        headers = {'AUTHORIZATION': f"Bearer {paired_token(make_user('ann'))[0]}"}
        assert [_status(path, headers) for path in (ASSETS, SUBMISSIONS)] == [None, 403]

    def test_revoked_client_token(self):
        token, row = paired_token(make_user('ann'))
        ClientToken.objects.filter(pk=row.pk).delete()
        assert _status(ASSETS, {'AUTHORIZATION': f'Bearer {token}'}) == 401

    @pytest.mark.parametrize('path, headers', [
        (ASSETS, {}),
        (OUTPUT, {'AUTHORIZATION': 'Token ' + 'a' * 40}),
        (ASSETS, {'AUTHORIZATION': 'Bearer not-a-token'}),
        ('/api/elsewhere/', {'AUTHORIZATION': 'Token abc'}),
    ])
    def test_refused_without_credentials(self, path, headers):
        assert _status(path, headers) == 401


def test_every_large_class_has_a_rule():
    """#270: a path without a rule is refused, so each class path needs one."""
    paths = [p for c in body_limits.BODY_CLASSES for p in c.paths]
    assert [p for p in paths if not p.startswith(tuple(prefix for prefix, _ in upload_auth._PATH_SCOPES))] == []


@pytest.mark.parametrize('broken', ['_judge', 'close', 'find'])
def test_an_error_fails_closed(mocker, broken):
    """#270: the gate never lets an upload through, or ends a thread, on an error."""
    if broken == 'close':
        mocker.patch('django.db.close_old_connections', side_effect=RuntimeError('database down'))
    elif broken == 'find':
        mocker.patch('rest_framework.authtoken.models.Token.objects.filter', side_effect=RuntimeError('database down'))
    else:
        mocker.patch.object(upload_auth, '_judge', side_effect=RuntimeError('database down'))
    assert _status(OUTPUT, {'AUTHORIZATION': 'Token abc'}) == 503


class TestListener:
    """The gate in a real listener; anonymous requests need no database."""

    @pytest.mark.parametrize('path', [ASSETS, OUTPUT, '/api/jobs/7/frames/', '/api/jobs/7/sound-result/'])
    def test_anonymous_refused_from_the_headers(self, serve, path):  # noqa: F811
        """#270: 401 before any body is sent; the app never runs."""
        port, app = serve()
        assert _post_with_length(port, path, LARGE, 0) == 401
        assert app.calls == []

    @pytest.mark.parametrize('framing', [f'Content-Length: {LARGE}', 'Transfer-Encoding: chunked'])
    def test_no_100_continue(self, serve, framing):  # noqa: F811
        """#270: an anonymous client is never asked for the body."""
        port, app = serve()
        with socket.create_connection(('127.0.0.1', port), timeout=10) as sock:
            sock.sendall(_head(port, ASSETS, f'{framing}\r\nExpect: 100-continue\r\n'))
            assert _statuses(_read_all(sock)) == [401]
        assert app.calls == []

    @pytest.mark.parametrize('length', [CEILING, CEILING + 1])
    def test_no_100_continue_over_the_ceiling(self, serve, length):  # noqa: F811
        """#592: a body Waitress refuses for its size is a 413 from the headers, never asked for."""
        port, app = serve()
        with socket.create_connection(('127.0.0.1', port), timeout=10) as sock:
            sock.sendall(_head(port, ASSETS, f'Content-Length: {length}\r\n{EXPECT}'))
            assert _statuses(_read_all(sock)) == [413]
        assert app.calls == []

    @pytest.mark.parametrize('authorization, challenge', [('Token abc', False), ('Bearer nope', True)])
    def test_refusal_is_json(self, serve, authorization, challenge):  # noqa: F811
        """#270: the manager's error shape; a ``Bearer`` 401 challenges as Django's does."""
        port, _ = serve()
        head = f'Content-Length: {LARGE}\r\nAuthorization: {authorization}\r\n'
        with socket.create_connection(('127.0.0.1', port), timeout=10) as sock:
            sock.sendall(_head(port, ASSETS, head))
            headers, _, body = _read_all(sock).partition(b'\r\n\r\n')
        assert b'Content-Type: application/json' in headers
        assert json.loads(body)['code'] in ('upload_auth_required', 'upload_not_allowed')
        assert (b'www-authenticate: bearer' in headers.lower()) is challenge

    def test_one_lookup_for_a_pipelined_chunk(self, serve, mocker):  # noqa: F811
        """#270: requests pipelined behind a refused one cost no query."""
        gate = mocker.patch.object(upload_auth, 'run_lookup', return_value=upload_auth.Unauthorized('no'))
        port, app = serve()
        request = _head(port, OUTPUT, f'Content-Length: {LARGE}\r\nAuthorization: Token abc\r\n')
        with socket.create_connection(('127.0.0.1', port), timeout=10) as sock:
            sock.sendall(request * 40)
            assert _statuses(_read_all(sock)) == [401]
        assert gate.call_count == 1
        assert app.calls == []

    def test_small_anonymous_body_reaches_the_app(self, serve, mocker):  # noqa: F811
        """#270: small bodies are Django's to judge, as before."""
        gate = mocker.spy(upload_auth, 'judge_headers')
        port, app = serve()
        assert _post_with_length(port, ASSETS, 100, 100) == 200
        assert app.calls == [(ASSETS, 100)]
        assert gate.call_count == 0

    @pytest.mark.django_db(transaction=True)
    def test_worker_token_streams_and_a_wrong_one_does_not(self, serve):  # noqa: F811
        """#270, #592: the lookup works on the gate thread."""
        authorization = _worker_headers()['AUTHORIZATION']
        port, app = serve()
        good = _post_streamed(port, OUTPUT, LARGE, chunked=False, extra=f'Authorization: {authorization}\r\n')
        assert _statuses(good) == [200]
        assert app.calls == [(OUTPUT, LARGE)]
        wrong = f"Content-Length: {LARGE}\r\nAuthorization: Token {'b' * 40}\r\n"
        with socket.create_connection(('127.0.0.1', port), timeout=10) as sock:
            sock.sendall(_head(port, OUTPUT, wrong))
            assert _statuses(_read_all(sock)) == [401]
        assert len(app.calls) == 1
