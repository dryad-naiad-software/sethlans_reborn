# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-OW-6: /media/ serves a project's files to its owner and to admins only."""
import uuid
from email.utils import formatdate

import pytest
from django.test import Client

from .helpers import make_project, make_user, sign_in

pytestmark = pytest.mark.django_db

BODY = b'rendered bytes'


@pytest.fixture
def media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    return tmp_path / 'media'


def put(media, *parts, data=BODY):
    path = media.joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def world(media):
    """Two users with a project and a file each, an admin, and one old-style folder."""
    ann, bob, boss = make_user('ann'), make_user('bob'), make_user('boss', staff=True)
    ann_project = make_project(ann, 'AnnProject')
    bob_project = make_project(bob, 'BobProject')
    put(media, 'assets', str(ann_project.pk), 'a.png', data=b'ann file')
    put(media, 'sequences', str(ann_project.pk), 'seq', 'frame.png', data=b'ann frame')
    put(media, 'assets', str(bob_project.pk), 'b.png', data=b'bob file')
    put(media, 'assets', 'ab12cd34', 'old.png', data=b'old style')
    put(media, 'assets', 'unknown_project', 'u.png', data=b'unknown')
    return {'ann': ann, 'bob': bob, 'boss': boss, 'ann_project': ann_project, 'bob_project': bob_project}


_OPEN = []


@pytest.fixture(autouse=True)
def _close_responses():
    """Every file response is closed after the test, so no file handle is left open."""
    yield
    while _OPEN:
        _OPEN.pop().close()


def get(client, path, **extra):
    _OPEN.append(response := client.get(f'/media/{path}', **extra))
    return response


def head(client, path):
    _OPEN.append(response := client.head(f'/media/{path}'))
    return response


def test_owner_and_admin_read_it_with_private_no_cache(world):
    """UR-OW-6: the owner and an admin get the file; the answer is private, no-cache."""
    path = f'assets/{world["ann_project"].pk}/a.png'
    for user in (world['ann'], world['boss']):
        response = get(sign_in(user), path)
        assert response.status_code == 200
        assert b''.join(response.streaming_content) == b'ann file'
        assert response['Cache-Control'] == 'private, no-cache'


def test_sequence_folders_follow_the_same_rule(world):
    """UR-OW-6: sequences/<project uuid>/... is the owner's too, with a deeper path."""
    path = f'sequences/{world["ann_project"].pk}/seq/frame.png'
    assert get(sign_in(world['ann']), path).status_code == 200
    assert get(sign_in(world['bob']), path).status_code == 404


def test_another_user_gets_the_answer_of_a_missing_file(world):
    """UR-OW-6: someone else's file and a file that is not there answer alike."""
    bob = sign_in(world['bob'])
    other = get(bob, f'assets/{world["ann_project"].pk}/a.png')
    missing = get(bob, f'assets/{world["bob_project"].pk}/nothing.png')
    assert (other.status_code, other.content) == (missing.status_code, missing.content) == (404, missing.content)


def test_anonymous_is_401_and_unsafe_methods_are_refused(world):
    """UR-OW-6: no session is 401; only GET and HEAD are served."""
    path = f'assets/{world["ann_project"].pk}/a.png'
    assert get(Client(), path).status_code == 401
    ann = sign_in(world['ann'])
    assert head(ann, path).status_code == 200
    assert ann.post(f'/media/{path}').status_code == 405


@pytest.mark.parametrize('path', ['assets/ab12cd34/old.png', 'assets/unknown_project/u.png'])
def test_other_paths_are_admin_only(world, path):
    """UR-OW-6: an old eight-character folder and assets/unknown_project/ are for admins."""
    assert get(sign_in(world['boss']), path).status_code == 200
    assert get(sign_in(world['ann']), path).status_code == 404


def test_an_upper_case_uuid_is_not_a_project_folder(world, media):
    """UR-OW-6: the second segment must be a lower-case uuid, else the path is admin-only."""
    upper = str(world['ann_project'].pk).upper()
    put(media, 'assets', upper, 'a.png')
    assert get(sign_in(world['ann']), f'assets/{upper}/a.png').status_code == 404
    assert get(sign_in(world['boss']), f'assets/{upper}/a.png').status_code == 200


def test_the_owner_check_runs_before_a_304(world):
    """UR-OW-6: the owner gets a 304 for an unchanged file; someone else gets the 404, never the 304."""
    path = f'assets/{world["ann_project"].pk}/a.png'
    since = formatdate(4_102_444_800, usegmt=True)  # year 2100: not modified since
    owner = get(sign_in(world['ann']), path, HTTP_IF_MODIFIED_SINCE=since)
    assert owner.status_code == 304
    assert owner['Cache-Control'] == 'private, no-cache'
    assert get(sign_in(world['bob']), path, HTTP_IF_MODIFIED_SINCE=since).status_code == 404


@pytest.mark.parametrize('tail', [
    pytest.param('../{other}/b.png', id='dotdot-slash'),
    pytest.param('..\\{other}\\b.png', id='dotdot-backslash'),
    pytest.param('%2e%2e/{other}/b.png', id='dotdot-encoded'),
    pytest.param('./a.png', id='dot'),
    pytest.param('a.png/', id='empty-segment'),
    pytest.param('x//a.png', id='double-slash'),
    pytest.param('C:/a.png', id='drive'),
    pytest.param('a.png%00', id='nul'),
])
def test_traversal_from_the_callers_own_project_is_404(world, tail):
    """UR-OW-6: a path that climbs out of the caller's own project is a 404 before any lookup."""
    own = world['ann_project'].pk
    path = f'assets/{own}/' + tail.format(other=world['bob_project'].pk)
    for user in (world['ann'], world['boss']):
        assert get(sign_in(user), path).status_code == 404


def test_a_link_out_of_the_folder_is_not_followed(world, media):
    """UR-OW-6: the resolved file must lie under the project's folder."""
    link = media / 'assets' / str(world['ann_project'].pk) / 'link.png'
    try:
        link.symlink_to(media / 'assets' / str(world['bob_project'].pk) / 'b.png')
    except OSError:
        pytest.skip('this system does not allow links')
    assert get(sign_in(world['ann']), f'assets/{world["ann_project"].pk}/link.png').status_code == 404


def test_a_folder_and_an_unknown_project_are_404(world):
    """UR-OW-6: a folder is never listed, and a project that does not exist has no files."""
    ann = sign_in(world['ann'])
    assert get(ann, f'assets/{world["ann_project"].pk}/seq').status_code == 404
    assert get(ann, f'assets/{uuid.uuid4()}/a.png').status_code == 404
