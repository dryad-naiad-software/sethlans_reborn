# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""/media/: which kinds of file a browser shows, and the headers every answer has."""
import mimetypes
from email.utils import formatdate

import pytest
from django.test import Client

from ..file_answers import close_file_answer
from .helpers import make_project, make_user, sign_in

pytestmark = pytest.mark.django_db


@pytest.fixture
def stored(settings, tmp_path):
    """``stored(name)``: the address of a file of that name in Ann's project."""
    settings.MEDIA_ROOT = str(tmp_path)
    project = make_project(make_user('ann'), 'AnnProject')
    folder = tmp_path / 'assets' / str(project.pk)
    folder.mkdir(parents=True)

    def put(name):
        (folder / name).write_bytes(b'content')
        return f'/media/assets/{project.pk}/{name}'
    put.ann = sign_in(project.owner)
    return put


def get(client, address, **extra):
    """The answer, read to its end and closed."""
    response = client.get(address, **extra)
    if response.streaming:
        assert b''.join(response.streaming_content) == b'content'
    close_file_answer(response)
    return response


def assert_restricted(response, sandbox='sandbox'):
    policy = response['Content-Security-Policy'].split('; ')
    assert "default-src 'none'" in policy and sandbox in policy
    assert not any(rule.startswith('script-src') for rule in policy)
    assert response['X-Content-Type-Options'] == 'nosniff'


@pytest.mark.parametrize('name, content_type', [
    ('a.png', 'image/png'), ('a.PNG', 'image/png'), ('a.jpg', 'image/jpeg'), ('a.jpeg', 'image/jpeg'),
    ('a.bmp', 'image/bmp'), ('a.tif', 'image/tiff'), ('a.mp4', 'video/mp4'), ('a.webm', 'video/webm'),
    ('a.mov', 'video/quicktime'), ('a.wav', 'audio/wav'),
])
def test_known_kinds_are_shown_with_our_own_type(stored, monkeypatch, name, content_type):
    """The type comes from the manager's table, not from the computer's."""
    monkeypatch.setattr(mimetypes, 'guess_type', lambda *args, **kwargs: ('text/plain', None))
    response = get(stored.ann, stored(name))
    assert (response.status_code, response['Content-Type']) == (200, content_type)
    assert not response.get('Content-Disposition', '').startswith('attachment')
    # A browser plays a video or a sound in a tab of its own only with the page's origin; scripts stay off.
    plays = content_type.startswith(('video/', 'audio/'))
    assert_restricted(response, 'sandbox allow-same-origin' if plays else 'sandbox')


@pytest.mark.parametrize('name', [
    'a.html', 'a.SVG', 'a.xml', 'a.png.html', 'a.js', 'a.exr', 'a.hdr', 'a.tga', 'a', 'a.svg.gz',
])
def test_every_other_kind_is_a_download(stored, name):
    """Also a file stored earlier under such a name."""
    response = get(stored.ann, stored(name))
    assert (response.status_code, response['Content-Type']) == (200, 'application/octet-stream')
    assert response['Content-Disposition'] == f'attachment; filename="{name}"'
    assert 'Content-Encoding' not in response
    assert_restricted(response)


def test_refusals_and_an_unchanged_file_have_the_headers_too(stored):
    """401, 404 and 304; a browser takes the headers of a 304 over for the copy it has."""
    address = stored('a.html')
    unchanged = get(stored.ann, address, HTTP_IF_MODIFIED_SINCE=formatdate(4_102_444_800, usegmt=True))
    missing, anonymous = get(stored.ann, f'{address}x'), get(Client(), address)
    assert [answer.status_code for answer in (unchanged, missing, anonymous)] == [304, 404, 401]
    for answer in (unchanged, missing, anonymous):
        assert_restricted(answer)
    assert unchanged['Content-Disposition'].startswith('attachment')
