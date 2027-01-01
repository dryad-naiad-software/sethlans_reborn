# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The API documentation page and the schema: for a signed-in admin only, and
with nothing from outside the manager, as the page runs in the admin's session.
"""
import os
import re
from urllib.parse import urlsplit

import pytest
from django.test import Client

from sethlans_manager.migration_runner import run_collectstatic_inprocess

from .accounts.helpers import client_token_client, make_user, sign_in
from .file_answers import close_file_answer
from .openapi_helpers import openapi_schema

pytestmark = pytest.mark.django_db
DOCS = '/api/docs/'
SCRIPT = '/api/docs/?script='
SCHEMA = '/api/schema/'
LOADED = re.compile(r'(?:src|href)="([^"]*)"')


@pytest.fixture
def admin():
    return sign_in(make_user('boss', staff=True))


def _page_files(page):
    """Every address the page loads."""
    return LOADED.findall(page.content.decode())


def _assert_json_refusal(resp, status):
    assert resp.status_code == status
    assert resp['Content-Type'] == 'application/json'
    assert resp.json()['detail']


class TestNothingFromOutside:
    def test_the_page_names_only_this_managers_addresses(self, admin):
        """No script, style or icon comes from another server."""
        page = admin.get(DOCS)
        assert page.status_code == 200
        files = _page_files(page)
        assert len(files) == 5  # icon, style, two scripts of Swagger UI, the start script
        for address in files:
            assert address.startswith('/') and not urlsplit(address).netloc
        assert '://' not in page.content.decode()
        assert '<script>' not in page.content.decode()  # the content policy refuses inline scripts

    def test_the_start_script_reads_our_schema_and_asks_no_validator(self, admin):
        """Without ``validatorUrl: null`` Swagger UI sends the schema's address to a server on the internet."""
        script = admin.get(SCRIPT)
        assert script.status_code == 200
        assert script['Content-Type'].startswith('application/javascript')
        text = script.content.decode()
        assert '"validatorUrl": null' in text
        assert 'url: "/api/schema/"' in text.replace('\\u002D', '-')
        assert '://' not in text

    def test_the_browser_is_told_to_refuse_anything_else(self, admin):
        """The content policy is the second line; the script holds a CSRF token, so no other page may load it."""
        for address in (DOCS, SCRIPT):
            resp = admin.get(address)
            rules = dict(rule.split(' ', 1) for rule in resp['Content-Security-Policy'].split('; '))
            assert rules['default-src'] == "'none'"
            assert rules['script-src'] == rules['connect-src'] == "'self'"
            assert 'http' not in resp['Content-Security-Policy']
            assert resp['Cross-Origin-Resource-Policy'] == 'same-origin'
            assert resp['Cache-Control'] == 'no-store'

    def test_every_file_of_the_page_is_served(self, admin, settings, tmp_path):
        """The files are collected and answered the way the running manager does it."""
        settings.STATIC_ROOT = tmp_path / 'staticfiles'
        settings.STATICFILES_DIRS = []
        settings.WHITENOISE_AUTOREFRESH = False
        run_collectstatic_inprocess()
        browser = Client()  # new, so its middleware reads the folder made above
        own_files = [address for address in _page_files(admin.get(DOCS)) if address.startswith('/static/')]
        assert len(own_files) == 4
        for address in own_files:
            resp = browser.get(address)
            assert resp.status_code == 200, address
            assert resp.getvalue(), address
            close_file_answer(resp)

    def test_a_start_after_an_upgrade_replaces_an_older_copy(self, settings, tmp_path):
        """The file names never change, and a copy made after the new version was built looks newer than it."""
        settings.STATIC_ROOT = tmp_path / 'staticfiles'
        settings.STATICFILES_DIRS = []
        run_collectstatic_inprocess()
        copy = settings.STATIC_ROOT / 'drf_spectacular_sidecar' / 'swagger-ui-dist' / 'swagger-ui.css'
        current = copy.read_bytes()
        copy.write_bytes(b'an older version')
        os.utime(copy, (2_000_000_000, 2_000_000_000))
        run_collectstatic_inprocess()
        assert copy.read_bytes() == current


@pytest.mark.parametrize('address', [DOCS, SCRIPT, SCHEMA], ids=['docs', 'start-script', 'schema'])
class TestAdminsOnly:
    def test_anonymous_is_sent_to_sign_in(self, address):
        _assert_json_refusal(Client().get(address), 401)

    def test_a_person_is_refused(self, address):
        _assert_json_refusal(sign_in(make_user('ann')).get(address), 403)

    def test_a_worker_is_refused(self, address, worker_with_token):
        _worker, client = worker_with_token
        _assert_json_refusal(client.get(address), 403)

    @pytest.mark.parametrize('kind', ['blender', 'unreal'])
    def test_an_admins_connected_computer_is_refused(self, address, kind):
        """A client token is not the admin's session."""
        _assert_json_refusal(client_token_client(make_user('boss', staff=True), kind).get(address), 403)

    def test_an_admin_who_must_change_the_password_is_refused(self, address, admin):
        from workers.models import Account
        Account.objects.update(must_change_password=True)
        resp = admin.get(address)
        assert (resp.status_code, resp.json()['code']) == (403, 'password_change_required')


def test_an_admin_reads_the_whole_schema(admin):
    """The served schema is the one made without a request (``manage.py spectacular``, the web app's types)."""
    resp = admin.get(SCHEMA, {'format': 'json'})
    assert resp.status_code == 200
    assert resp.json() == openapi_schema()
    yaml = admin.get(SCHEMA)
    assert yaml.status_code == 200
    assert yaml.content.startswith(b'openapi: ')
