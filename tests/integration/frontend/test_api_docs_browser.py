# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The API documentation page in a real browser: Swagger UI starts under the page's content policy, shows the
operations and asks nobody but the manager.

The real manager serves it (``_manager_worker_list_browser``) with the files its own start step collected.
The admin's session is given to the browser as a cookie, so the built Angular app is not needed.
"""
import pytest
from django.conf import settings as django_settings
from django.test import Client
from playwright.sync_api import expect

from sethlans_manager.migration_runner import run_collectstatic_inprocess

from . import _manager_worker_list_browser as lb


@pytest.fixture(scope='module')
def chromium():
    """This module's own Chromium (issue #277)."""
    with lb.own_chromium() as browser:
        yield browser


@pytest.fixture
def ui_page(chromium):
    context = chromium.new_context(viewport={'width': 1280, 'height': 800})
    yield context.new_page()
    context.close()


@pytest.fixture
def manager(monkeypatch, transactional_db, settings, tmp_path):
    monkeypatch.setenv('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')
    settings.STATIC_ROOT = tmp_path / 'staticfiles'
    settings.STATICFILES_DIRS = []
    settings.WHITENOISE_AUTOREFRESH = False  # as an installed manager runs
    run_collectstatic_inprocess()
    with lb.served_manager(settings, tmp_path) as base_url:
        yield base_url


def _sign_in(page, base_url):
    client = Client()
    assert client.login(username=lb.ADMIN_NAME, password=lb.ADMIN_PASSWORD)
    name = django_settings.SESSION_COOKIE_NAME
    page.context.add_cookies([{'name': name, 'value': client.cookies[name].value, 'url': base_url}])


def test_an_admin_reads_the_operations_and_nothing_is_asked_from_outside(manager, ui_page):
    """The operations appear and open, every request goes to the manager, the content policy stops nothing."""
    _sign_in(ui_page, manager)
    asked = []
    ui_page.on('request', lambda request: asked.append(request.url))
    errors = lb.watch_page(ui_page)

    ui_page.goto(f'{manager}/api/docs/')
    # Swagger UI draws the operations as the page is scrolled, so this is one near the top.
    operation = ui_page.locator('.opblock', has=ui_page.locator('[data-path="/api/account-settings/"]')).first
    expect(operation).to_be_visible(timeout=30_000)
    operation.locator('.opblock-summary-control').click()
    expect(operation.locator('.opblock-body')).to_contain_text('Responses')

    assert f'{manager}/api/schema/' in asked
    assert [url for url in asked if not url.startswith((f'{manager}/', 'data:', 'blob:'))] == []
    assert errors == []  # a content policy violation is a console error
