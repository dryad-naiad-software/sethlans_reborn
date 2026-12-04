# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``GET /api/blender-addon/`` through the real view and URL stack (Blender
add-on BA-MGR-9; chunk 2 integration test 7).

An admin's session login gets the zip built from the shipped add-on
source; a client token or a worker token cannot use it. A missing source
and a bad version are each a 503, and neither is kept: the next good
request builds the zip. The per-process zip cache is emptied around every
test.
"""
from contextlib import nullcontext
from unittest import mock

import pytest
from rest_framework.test import APIClient

from shared import blender_addon_build
from shared.blender_addon_build import build_addon_zip
from shared.version import get_version
from workers.views import blender_addon as view

pytestmark = pytest.mark.django_db

URL = '/api/blender-addon/'


@pytest.fixture(autouse=True)
def _fresh_addon_cache():
    view.reset_addon_cache()
    yield
    view.reset_addon_cache()


@pytest.fixture
def builds(mocker):
    """Count the view's real builds."""
    return mocker.patch.object(view, 'build_addon_zip', wraps=build_addon_zip)


def test_an_admin_session_downloads_the_built_zip_once(csrf_client, builds):
    """BA-MGR-9: 200 ``application/zip`` attachment with the build's bytes; a second request reuses them."""
    version = get_version()
    first = csrf_client.get(URL)
    assert first.status_code == 200
    assert first['Content-Type'] == 'application/zip'
    assert first['Content-Disposition'] == f'attachment; filename="sethlans-{version}.zip"'
    assert first.content == build_addon_zip(version)
    assert first['Content-Length'] == str(len(first.content))
    second = csrf_client.get(URL)
    assert (second.status_code, second.content) == (200, first.content)
    assert builds.call_count == 1


@pytest.mark.parametrize('caller', [
    lambda worker_with_token: APIClient(),
    lambda worker_with_token: worker_with_token[1],
], ids=['anonymous', 'worker Token'])
def test_only_an_admin_session_may_download(worker_with_token, caller):
    """BA-MGR-9: session auth and ``IsAdminNotWorker`` only; other callers get 401 or 403 and no zip.

    The client Bearer token case is in ``test_client_token_scope.py`` (BA-MGR-6).
    """
    resp = caller(worker_with_token).get(URL)
    assert resp.status_code in (401, 403)
    assert resp['Content-Type'] != 'application/zip'


@pytest.mark.parametrize('accept', [
    {'HTTP_ACCEPT': 'application/zip'},
    {'HTTP_ACCEPT': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'},
    {},
], ids=['zip', 'browser', 'none'])
def test_every_accept_gets_the_zip_or_a_json_error(csrf_client, accept):
    """BA-MGR-9: whatever ``Accept`` says, the 200 is the zip and an error is JSON (never HTML or 406)."""
    ok = csrf_client.get(URL, **accept)
    assert (ok.status_code, ok['Content-Type']) == (200, 'application/zip')
    with mock.patch.object(view, 'get_version', return_value='0.0.0+unknown'):
        unknown = csrf_client.get(URL, **accept)
    assert (unknown.status_code, unknown['Content-Type']) == (503, 'application/json')
    assert unknown.json() == {'detail': "The add-on version is unknown."}


@pytest.mark.parametrize('broken, detail', [
    (lambda tmp_path: mock.patch.object(blender_addon_build, 'addon_source_dir', return_value=tmp_path / 'none'),
     "The Blender add-on is not part of this install."),
    (lambda tmp_path: mock.patch.object(view, 'get_version', return_value='0.0.0+unknown'),
     "The add-on version is unknown."),
], ids=['source folder missing', 'version 0.0.0+unknown'])
def test_a_failed_build_is_503_and_not_kept(csrf_client, tmp_path, builds, broken, detail):
    """BA-MGR-9: each failure is a 503 with its text, and the next good request builds the zip."""
    with broken(tmp_path):
        resp = csrf_client.get(URL)
    assert (resp.status_code, resp.data) == (503, {'detail': detail})
    good = csrf_client.get(URL)
    assert good.status_code == 200
    assert good.content == build_addon_zip(get_version())
    assert builds.call_count == 2


def _source_missing(tmp_path):
    return mock.patch.object(blender_addon_build, 'addon_source_dir', return_value=tmp_path / 'none')


@pytest.mark.parametrize('broken, status, content_type', [
    (lambda tmp_path: nullcontext(), 200, 'application/zip'),
    (_source_missing, 503, 'application/json'),
], ids=['ready', 'source folder missing'])
def test_head_names_the_version_without_a_body(csrf_client, tmp_path, broken, status, content_type):
    """BA-MGR-9, BA-WEB-2: the web page reads the version from HEAD's attachment name; no body is sent."""
    with broken(tmp_path):
        resp = csrf_client.head(URL)
    assert (resp.status_code, resp['Content-Type']) == (status, content_type)
    assert resp.content == b''
    if status == 200:
        assert resp['Content-Disposition'] == f'attachment; filename="sethlans-{get_version()}.zip"'
