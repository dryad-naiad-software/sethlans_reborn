# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``GET /api/unreal-plugin/`` and ``GET /api/unreal-plugin/<series>/<os>/`` through the real view and URL stack
(UP-MGR-7, UP-MGR-8; chunk 3 integration test 8).

The plugin source, pins and build zips are a copy under ``tmp_path`` (``tests/unit/unreal_plugin/_plugin_zip_fakes``);
Windows is built and pinned, Linux and macOS are not.
"""
from unittest import mock

import pytest
from rest_framework.test import APIClient

from shared.unreal_plugin_build import cache, readiness
from shared.unreal_plugin_build.assemble import build_plugin_zip
from tests.unit.unreal_plugin._plugin_zip_fakes import install
from workers.models import ClientKind
from workers.services import client_pairing
from workers.views import unreal_plugin as view

from .client_token_helpers import bearer, paired_token

pytestmark = pytest.mark.django_db

LIST_URL = '/api/unreal-plugin/'
WIN_URL = '/api/unreal-plugin/5.8/windows/'
VERSION = '1.2.3'


@pytest.fixture
def plugin(monkeypatch, tmp_path):
    """A pinned Windows build under a temporary bundle root; the version is 1.2.3."""
    world = install(monkeypatch, tmp_path)
    world.add(platform='Win64')
    monkeypatch.setattr(view, 'get_version', lambda: VERSION)
    yield world
    readiness.reset()
    cache.reset()


def test_the_list_has_one_ready_and_two_not_built_platforms(csrf_client, plugin):
    """UP-MGR-7: shape, order Windows/Linux/macOS, ``size`` and ``sha256`` of the final zip, null when not ready."""
    resp = csrf_client.get(LIST_URL)
    assert resp.status_code == 200
    body = resp.json()
    assert body['version'] == VERSION
    assert [e['engine'] for e in body['engines']] == ['5.8']
    win, linux, mac = body['engines'][0]['builds']
    cached = cache.get('5.8', 'Win64', VERSION)
    assert win == {'os': 'windows', 'platform': 'Win64', 'ready': True, 'reason': None,
                   'file_name': f'SethlansUnreal-{VERSION}-UE5.8-Win64.zip',
                   'size': cached.size, 'sha256': cached.sha256}
    for row, os_name, platform in ((linux, 'linux', 'Linux'), (mac, 'macos', 'Mac')):
        assert row == {'os': os_name, 'platform': platform, 'ready': False, 'reason': 'not_built',
                       'file_name': None, 'size': None, 'sha256': None}


def test_a_cache_build_failure_shows_bad_build(csrf_client, plugin):
    """UP-MGR-7: a ready platform whose assembly fails is listed ``ready: false, bad_build``."""
    with mock.patch.object(cache, 'build_plugin_zip', side_effect=ValueError('boom')):
        win = csrf_client.get(LIST_URL).json()['engines'][0]['builds'][0]
    assert (win['ready'], win['reason'], win['size']) == (False, 'bad_build', None)


def test_the_zip_is_a_file_response_with_the_assembly_bytes(csrf_client, plugin):
    """UP-MGR-8: attachment name, ``Content-Length`` and the same bytes as the assembly."""
    resp = csrf_client.get(WIN_URL)
    assert resp.status_code == 200
    assert resp.streaming
    assert resp['Content-Type'] == 'application/zip'
    assert resp['Content-Disposition'] == f'attachment; filename="SethlansUnreal-{VERSION}-UE5.8-Win64.zip"'
    body = b''.join(resp.streaming_content)
    assert resp['Content-Length'] == str(len(body))
    assert body == build_plugin_zip('5.8', 'Win64', VERSION, readiness.check('5.8', 'Win64'))


@pytest.mark.parametrize('url, detail', [
    ('/api/unreal-plugin/5.8/linux/', 'The Unreal plugin is not built for Linux with this manager version yet.'),
    ('/api/unreal-plugin/5.8/macos/', 'The Unreal plugin is not built for macOS with this manager version yet.'),
], ids=['linux', 'macos'])
def test_a_platform_that_is_not_built_is_404(csrf_client, plugin, url, detail):
    """UP-MGR-8: 404 with the platform's display name."""
    resp = csrf_client.get(url)
    assert (resp.status_code, resp.json()) == (404, {'detail': detail})


@pytest.mark.parametrize('url', ['/api/unreal-plugin/5.8/amiga/', '/api/unreal-plugin/5.7/windows/',
                                 '/api/unreal-plugin/5.80/windows/'])
def test_an_unknown_os_or_series_is_404(csrf_client, plugin, url):
    """UP-MGR-8: the converters stop anything but a supported series and OS before the view."""
    assert csrf_client.get(url).status_code == 404


@pytest.mark.parametrize('url', [LIST_URL, WIN_URL], ids=['list', 'download'])
def test_a_non_semver_version_is_503(csrf_client, plugin, url, monkeypatch):
    """UP-MGR-7, UP-MGR-8: the unknown-version fallback is a 503 with its text."""
    monkeypatch.setattr(view, 'get_version', lambda: '0.0.0+unknown')
    resp = csrf_client.get(url)
    assert (resp.status_code, resp.json()) == (503, {'detail': 'The plugin version is unknown.'})


def _unreal_token(user):
    code, _ = client_pairing.create_code(user, ClientKind.UNREAL)
    return client_pairing.redeem_code(
        code=client_pairing.normalize_code(code), client_kind=ClientKind.UNREAL,
        computer_name='Artist PC', client_version='1.0.0', host_version='5.8.4-58902052',
    ).token


@pytest.mark.parametrize('url', [LIST_URL, WIN_URL], ids=['list', 'download'])
@pytest.mark.parametrize('kind', ['anonymous', 'blender', 'unreal'])
def test_only_an_admin_session_may_download(plugin, admin_user, url, kind):
    """UP-MGR-7, UP-MGR-8: anonymous and both client token kinds get 401 or 403 and no zip."""
    client = {'anonymous': lambda: APIClient(),
              'blender': lambda: bearer(paired_token(admin_user)[0]),
              'unreal': lambda: bearer(_unreal_token(admin_user))}[kind]()
    resp = client.get(url)
    assert resp.status_code == (401 if kind == 'anonymous' else 403)
    assert resp['Content-Type'] == 'application/json'


def test_an_assembly_failure_on_download_is_the_not_built_404(csrf_client, plugin):
    """UP-MGR-8: a failing assembly is logged with its traceback and answered as not built, never a 500."""
    with mock.patch.object(cache, 'build_plugin_zip', side_effect=ValueError('boom')):
        with mock.patch.object(view.logger, 'exception') as logged:
            resp = csrf_client.get(WIN_URL)
    assert (resp.status_code, resp.json()) == (
        404, {'detail': 'The Unreal plugin is not built for Windows with this manager version yet.'})
    assert logged.call_count == 1


def test_accept_and_format_never_change_the_answer_type(csrf_client, plugin):
    """UP-MGR-7: a browser's ``Accept`` and ``?format=api`` still get JSON."""
    resp = csrf_client.get(LIST_URL + '?format=api', HTTP_ACCEPT='text/html')
    assert (resp.status_code, resp['Content-Type']) == (200, 'application/json')
