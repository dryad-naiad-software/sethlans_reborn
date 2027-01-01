# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a browser may do with a stored file.

The kinds a browser shows are listed here, by the ending of the stored name, with their content type.  The
``mimetypes`` module is not asked: it also reads tables of the computer, so its answers differ from one manager to
the next.  Everything that is not listed is a download, whatever it is called and whenever it was stored.
"""

import os

from django.utils.http import content_disposition_header

from .constants_video import CONTAINER_CONTENT_TYPES

# EXR, HDR and TGA are left out on purpose: no browser shows them, so they are downloads.
SHOWN_TYPES = {
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.bmp': 'image/bmp',
    '.tif': 'image/tiff',
    '.tiff': 'image/tiff',
    '.wav': 'audio/wav',
    **{f'.{container}': content_type for container, content_type in CONTAINER_CONTENT_TYPES.items()},
}
DOWNLOAD_TYPE = 'application/octet-stream'

# For a file opened on its own in a tab: the browser's own page for a picture or a video needs its style, the
# picture or video itself and nothing else.  A file used inside the web app's pages is not affected.
CONTENT_SECURITY_POLICY = "default-src 'none'; img-src 'self'; media-src 'self'; style-src 'unsafe-inline'; sandbox"
# Chromium loads a video or a sound for its own page only when that page keeps its origin. Scripts stay off.
PLAYER_POLICY = f'{CONTENT_SECURITY_POLICY} allow-same-origin'


def set_type(response, name):
    """Give the answer with the stored file ``name`` its content type, and make it a download unless it is shown."""
    shown = SHOWN_TYPES.get(os.path.splitext(name)[1].lower())
    response['Content-Type'] = shown or DOWNLOAD_TYPE
    del response['Content-Encoding']  # guessed from a second ending, as in ``a.png.gz``
    if shown is None:
        response['Content-Disposition'] = content_disposition_header(True, os.path.basename(name))


def restrict(response):
    """The headers every answer below ``/media/`` carries, also a refusal or a 304."""
    plays = response.get('Content-Type', '').startswith(('video/', 'audio/'))
    response['Content-Security-Policy'] = PLAYER_POLICY if plays else CONTENT_SECURITY_POLICY
    response['X-Content-Type-Options'] = 'nosniff'
    return response
