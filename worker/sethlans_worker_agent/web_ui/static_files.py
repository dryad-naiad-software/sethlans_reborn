# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The files of the worker page, by a fixed list of names (issue #884).

A request's path is only looked up in :data:`FILES`; no part of it ever reaches the file system.
Every file goes out with :data:`SECURITY_HEADERS`: the page loads scripts, styles, fonts, pictures
and data from this worker only, runs no inline script or style, and cannot be framed.
"""
import os
from typing import Callable, Iterable

from sethlans_worker_agent.web_ui.http_helpers_wsgi import send_json_wsgi

STATIC_DIR = os.path.join(os.path.dirname(__file__), 'static')

SECURITY_HEADERS = (
    ('Content-Security-Policy',
     "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
     "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
    ('X-Content-Type-Options', 'nosniff'),
    ('X-Frame-Options', 'DENY'),
    ('Referrer-Policy', 'no-referrer'),
    ('Cache-Control', 'no-cache'),  # a new version of the worker is seen at the next load
)

_HTML = 'text/html; charset=utf-8'
_CSS = 'text/css; charset=utf-8'
_SCRIPT = 'text/javascript; charset=utf-8'
_FONT = 'font/woff2'
_FONTS = ('fjalla-one-latin-400', 'fjalla-one-latin-ext-400', 'source-sans-3-latin-400', 'source-sans-3-latin-600',
          'source-sans-3-latin-ext-400', 'source-sans-3-latin-ext-600')

# Request path -> (path under STATIC_DIR, content type).
FILES = {
    '/': ('index.html', _HTML),
    '/index.html': ('index.html', _HTML),
    '/app.css': ('app.css', _CSS),
    '/theme.js': ('theme.js', _SCRIPT),
    '/core.js': ('core.js', _SCRIPT),
    '/access.js': ('access.js', _SCRIPT),
    '/cards-text.js': ('cards-text.js', _SCRIPT),
    '/cards-switches.js': ('cards-switches.js', _SCRIPT),
    '/cards.js': ('cards.js', _SCRIPT),
    '/now.js': ('now.js', _SCRIPT),
    '/status.js': ('status.js', _SCRIPT),
    '/when.js': ('when.js', _SCRIPT),
    '/app.js': ('app.js', _SCRIPT),
    '/logo-white.png': ('logo-white.png', 'image/png'),
    '/fonts/LICENSE.txt': ('fonts/LICENSE.txt', 'text/plain; charset=utf-8'),
    **{f'/fonts/{name}-normal.woff2': (f'fonts/{name}-normal.woff2', _FONT) for name in _FONTS},
}


def send_file(start_response: Callable, path: str) -> Iterable[bytes]:
    """Answer the listed request path ``path``; 404 JSON when its file is missing."""
    name, content_type = FILES[path]
    try:
        with open(os.path.join(STATIC_DIR, *name.split('/')), 'rb') as handle:
            content = handle.read()
    except FileNotFoundError:
        return send_json_wsgi(start_response, {'error': 'Not Found'}, 404)
    start_response('200 OK', [('Content-Type', content_type), ('Content-Length', str(len(content))),
                              *SECURITY_HEADERS])
    return [content]
