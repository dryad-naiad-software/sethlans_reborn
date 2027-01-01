# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: ``GET``/``PUT /api/sethlans-share/`` (Unreal foundation
FR-MS-1, FR-MS-2, FR-MS-6, FR-T-3, AC-32).
"""

from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from shared import proxy_trust
from workers.models import Job, ManagerSettings
from workers.views import sethlans_share as share_view

from .unreal_helpers import BUILD, RENDER_SETTINGS, caps, set_share, unreal_asset

URL = '/api/sethlans-share/'
CANONICAL = r'\\fileserver.example\projects\unreal'


@pytest.fixture
def user_client(db):
    user = get_user_model().objects.create_user(username='artist', password='x')
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _stored():
    return ManagerSettings.objects.values_list('sethlans_share', flat=True).get(pk=1)


@pytest.mark.django_db
class TestPermissions:

    def test_put_requires_an_admin(self, user_client, worker_with_token):
        _worker, worker_client = worker_with_token
        # An anonymous caller is 401 (#454: a browser with no session goes to log in).
        for client, status in ((user_client, 403), (worker_client, 403), (APIClient(), 401)):
            resp = client.put(URL, {'sethlans_share': CANONICAL}, format='json')
            assert resp.status_code == status
        assert _stored() == ''

    def test_put_refuses_a_staff_worker_account(self, worker_with_token):
        worker, client = worker_with_token
        worker.user.is_staff = True
        worker.user.save(update_fields=['is_staff'])
        resp = client.put(URL, {'sethlans_share': CANONICAL}, format='json')
        assert resp.status_code == 403
        assert _stored() == ''

    def test_get_for_admins_not_for_workers_or_plain_users(self, admin_client, user_client, worker_with_token):
        """An admin reads it; a worker and a user without the Unreal tick (UR-DO-4; ``user_client`` has no account) do not."""
        set_share(CANONICAL)
        _worker, worker_client = worker_with_token
        resp = admin_client.get(URL)
        assert resp.status_code == 200
        assert resp.data == {'sethlans_share': CANONICAL}
        assert user_client.get(URL).status_code == 403
        assert worker_client.get(URL).status_code == 403
        assert APIClient().get(URL).status_code == 401  # #454: no session


@pytest.mark.django_db
class TestPut:

    @pytest.mark.parametrize('value, stored', [
        (r'\\FILESERVER.EXAMPLE\projects\unreal', CANONICAL),
        (CANONICAL + '\\', CANONICAL),
        (r'\\nas.lan\sethlans', r'\\nas.lan\sethlans'),
    ])
    def test_stores_the_canonical_form(self, admin_client, value, stored):
        resp = admin_client.put(URL, {'sethlans_share': value}, format='json')
        assert resp.status_code == 200, resp.data
        assert resp.data == {'sethlans_share': stored}
        assert _stored() == stored

    @pytest.mark.parametrize('value', ['C:\\share', CANONICAL + ' '], ids=['drive-letter', 'trailing-space'])
    def test_rejects_a_bad_share_and_stores_nothing(self, admin_client, value):
        """Every rule is in the unit tests of ``validate_unc_dir``; the space shows that the field trims nothing."""
        resp = admin_client.put(URL, {'sethlans_share': value}, format='json')
        assert resp.status_code == 400
        assert list(resp.data) == ['sethlans_share']
        assert _stored() == ''

    def test_empty_clears(self, admin_client):
        set_share(CANONICAL)
        resp = admin_client.put(URL, {'sethlans_share': ''}, format='json')
        assert (resp.status_code, resp.data) == (200, {'sethlans_share': ''})
        assert _stored() == ''

    def test_single_label_host_warns_but_stores(self, admin_client):
        resp = admin_client.put(URL, {'sethlans_share': r'\\nas\sethlans'}, format='json')
        assert resp.status_code == 200
        assert resp.data['warnings'] == [share_view.SINGLE_LABEL_WARNING]
        assert _stored() == r'\\nas\sethlans'

    def test_dotted_host_has_no_warnings(self, admin_client):
        resp = admin_client.put(URL, {'sethlans_share': CANONICAL}, format='json')
        assert 'warnings' not in resp.data

    def test_audit_line(self, admin_client):
        set_share(r'\\old.lan\share')
        with patch.object(share_view, 'logger') as log:
            admin_client.put(URL, {'sethlans_share': CANONICAL}, format='json')
        log.warning.assert_called_once()
        args = log.warning.call_args.args
        assert args[0] % args[1:] == (
            f"Sethlans share changed by admin from 127.0.0.1: "
            f"'\\\\old.lan\\share' -> '{CANONICAL}'"
        )

    def test_missing_settings_row_is_503_not_500(self, admin_client):
        ManagerSettings.objects.all().delete()
        resp = admin_client.put(URL, {'sethlans_share': CANONICAL}, format='json')
        assert resp.status_code == 503
        assert admin_client.get(URL).data == {'sethlans_share': ''}

    def test_username_is_escaped_in_the_audit_line(self, db):
        user = get_user_model().objects.create_superuser(username='ad\nmin', password='x')
        client = APIClient()
        client.force_authenticate(user=user)
        with patch.object(share_view, 'logger') as log:
            client.put(URL, {'sethlans_share': CANONICAL}, format='json')
        args = log.warning.call_args.args
        assert '\n' not in args[1]
        assert args[1] == r'ad\nmin'

    def test_enrollment_key_timestamp_is_unchanged(self, admin_client):
        before = ManagerSettings.objects.get(pk=1).enrollment_key_updated_at
        admin_client.put(URL, {'sethlans_share': CANONICAL}, format='json')
        assert ManagerSettings.objects.get(pk=1).enrollment_key_updated_at == before


@pytest.mark.django_db
class TestNonCanonicalStoredValue:
    """A value written around the view is treated as not configured."""

    def test_get_claim_and_routing_note(self, admin_client, worker_with_token):
        set_share(r'\\FILESERVER.EXAMPLE\share')
        worker, client = worker_with_token
        worker.unreal_capabilities = caps(share=r'\\fileserver.example\share')
        worker.save(update_fields=['unreal_capabilities'])
        job = Job.objects.create(
            name='ShareJob', asset=unreal_asset(), output_file_pattern='//r/f.png',
            render_settings=RENDER_SETTINGS, render_device='GPU',
        )
        assert admin_client.get(URL).data == {'sethlans_share': ''}
        note = admin_client.get(f'/api/jobs/{job.pk}/').data['routing_note']
        assert note == "The Sethlans share is not configured."
        resp = client.post(f'/api/jobs/{job.pk}/claim/', {'worker_id': worker.pk}, format='json')
        assert (resp.status_code, resp.data) == (409, {'error': "The Sethlans share is not configured."})
        assert job.engine_build == BUILD


@pytest.mark.django_db
class TestHeartbeatCarriesNoShare:

    def test_registration_and_heartbeat(self, make_worker_client):
        set_share(CANONICAL)
        _worker, client, _token = make_worker_client('share-hb')
        reg = client.post('/api/heartbeat/', {'hostname': 'share-hb', 'os': 'Windows'}, format='json')
        beat = client.post('/api/heartbeat/', {'hostname': 'share-hb'}, format='json')
        for resp in (reg, beat):
            assert resp.status_code == 200, resp.data
            assert 'sethlans_share' not in resp.data


@pytest.mark.django_db
def test_the_log_of_a_change_names_the_proven_client_address(admin_client, monkeypatch, mocker):
    """Behind Caddy every request comes from loopback; the address Caddy saw counts, and only with its secret."""
    monkeypatch.setenv(proxy_trust.SECRET_ENV, 'secret-of-this-start')
    log = mocker.patch('workers.views.sethlans_share.logger').warning
    for secret in ('secret-of-this-start', 'wrong'):
        resp = admin_client.put(URL, {'sethlans_share': ''}, format='json', HTTP_X_FORWARDED_FOR='203.0.113.8',
                                **{proxy_trust.SECRET_META_KEY: secret})
        assert resp.status_code == 200, resp.data
    assert [call.args[2] for call in log.call_args_list] == ['203.0.113.8', '127.0.0.1']
