# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""WSGI unit tests for ``worker/sethlans_worker_agent/web_ui/wsgi_app.py``.

Covers static routes, the status snapshot route, and the absence of
setup routes (setup-rebuild FR-WK-7). Control-plane endpoints
(``/api/control/*``) are exercised in the sibling
``test_wsgi_app_control.py`` and ``test_wsgi_app_config.py`` files.
"""

import json

import pytest

from sethlans_worker_agent.web_ui import auth, static_files
from sethlans_worker_agent.web_ui import wsgi_app as wsgi_app_module

from tests.unit.worker._wsgi_helpers import (
    StartResponseRecorder,
    drain,
    make_environ,
)

# Fixtures ``fresh_shutdown_event`` and ``bearer_header`` are declared
# in ``conftest.py``.


# --- GET routes ---------------------------------------------------

class TestStaticRoutes:
    """#884: the page and its files are a fixed list of names, each sent with the security headers."""

    @pytest.mark.parametrize('path, name, content_type', [
        ('/', 'index.html', 'text/html; charset=utf-8'),
        ('/index.html', 'index.html', 'text/html; charset=utf-8'),
        ('/app.js', 'app.js', 'text/javascript; charset=utf-8'),
    ])
    def test_a_listed_name_serves_its_file(self, tmp_path, mocker, path, name, content_type):
        (tmp_path / name).write_bytes(b'content of ' + name.encode())
        mocker.patch.object(static_files, 'STATIC_DIR', str(tmp_path))
        rec = StartResponseRecorder()

        body = drain(wsgi_app_module.app(make_environ(path), rec))

        assert (rec.status_code, body) == (200, b'content of ' + name.encode())
        assert rec.header('Content-Type') == content_type
        for header, value in static_files.SECURITY_HEADERS:
            assert rec.header(header) == value

    def test_a_listed_file_that_is_missing_answers_404(self, tmp_path, mocker):
        mocker.patch.object(static_files, 'STATIC_DIR', str(tmp_path))
        rec = StartResponseRecorder()

        body = drain(wsgi_app_module.app(make_environ('/app.css'), rec))

        assert (rec.status_code, json.loads(body)) == (404, {'error': 'Not Found'})

    def test_the_page_allows_nothing_from_another_host_and_no_inline_code(self):
        policy = dict(static_files.SECURITY_HEADERS)['Content-Security-Policy']
        sources = {part.split()[0]: part.split()[1:] for part in policy.split(';')}

        assert sources['default-src'] == ["'none'"]
        assert all(value in (["'none'"], ["'self'"]) for value in sources.values())

    @pytest.mark.parametrize('path', ['/static/app.js', '/fonts/../app.js', '/../status.py', '/app.js/', '/APP.JS'])
    def test_any_other_path_reads_no_file(self, mocker, path):
        opened = mocker.patch.object(static_files, 'open', create=True)
        rec = StartResponseRecorder()

        drain(wsgi_app_module.app(make_environ(path), rec))

        assert rec.status_code == 404
        opened.assert_not_called()

    @pytest.mark.parametrize('path', ['/nope', '/setup', '/api/setup/status/'])
    def test_unknown_get_returns_404(self, path):
        """FR-WK-7: the worker serves no setup routes; they are unknown paths like any other."""
        rec = StartResponseRecorder()
        body = drain(
            wsgi_app_module.app(make_environ(path), rec),
        )
        assert rec.status_code == 404
        assert json.loads(body) == {'error': 'Not Found'}

    def test_unsupported_method_returns_405(self):
        rec = StartResponseRecorder()
        body = drain(
            wsgi_app_module.app(make_environ('/', method='PUT'), rec),
        )
        assert rec.status_code == 405
        assert json.loads(body) == {'error': 'Method Not Allowed'}


class TestStatusRoute:
    def test_status_returns_snapshot(self, mocker):
        mocker.patch.object(wsgi_app_module.access, 'check', return_value=auth.OK)
        mocker.patch(
            'sethlans_worker_agent.web_ui.wsgi_app.get_status_snapshot',
            return_value={'state': 'idle', 'ok': True},
        )
        rec = StartResponseRecorder()
        body = drain(
            wsgi_app_module.app(make_environ('/api/status'), rec),
        )
        assert rec.status_code == 200
        assert json.loads(body) == {'state': 'idle', 'ok': True}
        assert rec.header('Content-Type') == 'application/json'
