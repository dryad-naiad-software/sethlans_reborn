# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for the animation frames zip (video-output spec
VO-ZIP-1..4, G1): ``GET /api/animations/<id>/download/``.

Covers: more than 1,000 frames stream as one stored zip in frame order with
no temporary file (no cap); the tiled source is the assembled frames; a
missing, empty, out-of-root, non-regular or disallowed frame is 409 naming
its entry, sends no body and frees the slot; no DONE frame is 404; the
animation is looked up before a slot is taken, and the slot before the
frames are checked; admin only; the old cap is gone from the view.
"""

import io
import os
import pathlib
import tempfile
import time
import zipfile
from types import SimpleNamespace
from unittest import mock

import pytest
from django.db import connections
from django.http import StreamingHttpResponse

from workers.models import Animation, AnimationFrame, Job, JobStatus
from workers.views import animation_downloads, animations
from workers.views import zip_stream
from workers.views.zip_stream import SLOTS, ZIP_BUSY

pytestmark = pytest.mark.django_db
URL = '/api/animations/{}/download/'
FRAMES_DIR = 'anim_frames'


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    settings.SETHLANS_MAX_CONCURRENT_ZIP_DOWNLOADS = 2
    os.makedirs(os.path.join(settings.MEDIA_ROOT, FRAMES_DIR))
    return settings.MEDIA_ROOT


@pytest.fixture(autouse=True)
def slots_free():
    yield
    assert SLOTS.active == 0, "a zip download kept its slot"


def _animation(project, asset, tiling='NONE'):
    return Animation.objects.create(
        project=project, name='Spin Cycle 01', asset=asset, output_file_pattern='//render/#.png',
        start_frame=1, end_frame=1001, tiling_config=tiling,
    )


def _frame_file(media, frame, extension='.png'):
    """Write a 1-byte frame file under ``MEDIA_ROOT`` and return its stored name."""
    name = f'{FRAMES_DIR}/out_{frame:05d}{extension}'
    with open(os.path.join(media, name), 'wb') as handle:
        handle.write(bytes([frame % 256]))
    return name


def _jobs(animation, media, frames, status=JobStatus.DONE):
    Job.objects.bulk_create([
        Job(animation=animation, asset=animation.asset, name=f'f{frame}', output_file_pattern='//render/#.png',
            start_frame=frame, end_frame=frame, status=status, output_file=_frame_file(media, frame))
        for frame in frames
    ])


def _link_out_of_root(media):
    """``<MEDIA_ROOT>/anim_frames/link`` as a link (a junction on Windows) to a folder outside ``MEDIA_ROOT``."""
    target = os.path.join(os.path.dirname(media), 'elsewhere')
    os.makedirs(target)
    pathlib.Path(target, 'x.png').write_bytes(b'x')
    link = os.path.join(media, FRAMES_DIR, 'link')
    if os.name == 'nt':
        import _winapi
        _winapi.CreateJunction(target, link)
    else:
        os.symlink(target, link, target_is_directory=True)
    assert os.path.isfile(os.path.join(link, 'x.png'))


def _close(resp):
    """Close a streamed response as the WSGI server does, without closing the test's DB connection.

    See ``tests/integration/manager/sequence/test_downloads.py::_close``.
    """
    with mock.patch.object(connections['default'], 'close_if_unusable_or_obsolete'):
        resp.close()


def _zip(resp):
    data = b''.join(resp.streaming_content)
    _close(resp)
    archive = zipfile.ZipFile(io.BytesIO(data))
    assert archive.testzip() is None
    return archive


class TestStream:

    def test_1001_frames_stream_in_frame_order(self, admin_client, project, asset, media):
        """VO-ZIP-1, VO-ZIP-2, G1: 1,001 DONE frames, one stored zip in frame order, no temporary file."""
        animation = _animation(project, asset)
        _jobs(animation, media, range(1001, 0, -1))
        _jobs(animation, media, [2000], status=JobStatus.ERROR)
        with mock.patch.object(tempfile, 'SpooledTemporaryFile', side_effect=AssertionError('spooled')), \
                mock.patch.object(tempfile, 'TemporaryFile', side_effect=AssertionError('temp file')), \
                mock.patch.object(tempfile, 'NamedTemporaryFile', side_effect=AssertionError('temp file')):
            resp = admin_client.get(URL.format(animation.pk))
            assert resp.status_code == 200 and isinstance(resp, StreamingHttpResponse)
            assert SLOTS.active == 1
            archive = _zip(resp)
        assert resp['Content-Type'] == 'application/zip'
        assert resp['Content-Disposition'] == 'attachment; filename="spin-cycle-01.zip"'
        infos = archive.infolist()
        assert [info.filename for info in infos] == [f'frame_{frame:04d}.png' for frame in range(1, 1002)]
        assert {info.compress_type for info in infos} == {zipfile.ZIP_STORED}
        assert [archive.read(info)[0] for info in infos[254:258]] == [255, 0, 1, 2]

    def test_tiled_animation_zips_its_assembled_frames(self, admin_client, project, asset, media):
        """VO-ZIP-2: a tiled animation's entries are its DONE assembled frames, never the tile jobs."""
        animation = _animation(project, asset, tiling='2x2')
        AnimationFrame.objects.bulk_create([
            AnimationFrame(animation=animation, frame_number=frame, status=state,
                           output_file=_frame_file(media, frame, '.exr'))
            for frame, state in ((3, 'DONE'), (1, 'DONE'), (2, 'ASSEMBLING'))
        ])
        _jobs(animation, media, [1, 3])
        archive = _zip(admin_client.get(URL.format(animation.pk)))
        assert archive.namelist() == ['frame_0001.exr', 'frame_0003.exr']
        assert archive.read('frame_0003.exr') == b'\x03'


class TestRefused:

    @pytest.mark.parametrize('stored, make, entry', [
        ('missing.png', None, 'frame_0002.png'),
        ('', None, 'frame_0002'),
        ('notes.txt', 'file', 'frame_0002.txt'),
        ('../../outside.png', 'file', 'frame_0002.png'),
        ('folder.png', 'dir', 'frame_0002.png'),
        ('link/x.png', 'link', 'frame_0002.png'),
    ], ids=['missing', 'empty', 'extension', 'outside', 'not-a-file', 'link-outside'])
    def test_bad_frame_is_409_naming_it(self, admin_client, project, asset, media, stored, make, entry):
        """VO-ZIP-2, VO-ZIP-3: one bad DONE frame refuses the zip (409, no body) and frees the slot."""
        animation = _animation(project, asset)
        _jobs(animation, media, [1, 3])
        if make == 'link':
            _link_out_of_root(media)
        elif make:
            path = os.path.join(media, FRAMES_DIR, stored)
            if make == 'dir':
                os.makedirs(path)
            else:
                pathlib.Path(path).write_bytes(b'x')
        name = f'{FRAMES_DIR}/{stored}' if stored else ''
        Job.objects.create(animation=animation, asset=asset, name='f2', output_file_pattern='//render/#.png',
                           start_frame=2, end_frame=2, status=JobStatus.DONE, output_file=name)
        resp = admin_client.get(URL.format(animation.pk))
        assert (resp.status_code, resp.data, resp.streaming) == (409, {'error': (
            f"A frame file of this animation is missing or unreadable ({entry}); render that frame again.")}, False)
        assert SLOTS.active == 0

    def test_no_done_frame_is_404(self, admin_client, project, asset, media):
        """VO-ZIP-3: no DONE frame answers 404 and frees the slot."""
        animation = _animation(project, asset)
        _jobs(animation, media, [1], status=JobStatus.RENDERING)
        resp = admin_client.get(URL.format(animation.pk))
        assert (resp.status_code, resp.data) == (404, {'error': 'No completed frames available for download.'})
        assert SLOTS.active == 0

    def test_lookup_then_slot_then_frames(self, admin_client, project, asset):
        """VO-ZIP-3: unknown animation is 404 before a slot; every slot busy is 429 before the frames are read."""
        animation = _animation(project, asset)
        held = [SLOTS.take(), SLOTS.take()]
        try:
            with mock.patch.object(animation_downloads, 'frame_rows', side_effect=AssertionError('read')):
                assert admin_client.get(URL.format(animation.pk + 1000)).status_code == 404
                resp = admin_client.get(URL.format(animation.pk))
            assert (resp.status_code, resp.data) == (429, {'error': ZIP_BUSY})
        finally:
            for lease in held:
                lease.give_back()

    def test_frames_are_checked_while_the_slot_is_held(self, admin_client, project, asset, media):
        """VO-ZIP-3: the slot is taken before any frame file is looked at."""
        animation = _animation(project, asset)
        _jobs(animation, media, [1])
        seen = []
        real = animation_downloads.readable_file
        with mock.patch.object(animation_downloads, 'readable_file',
                               side_effect=lambda path: seen.append(SLOTS.active) or real(path)):
            _close(admin_client.get(URL.format(animation.pk)))
        assert seen == [1]

    def test_worker_cannot_download(self, project, asset, worker_with_token):
        """Security (VO-ZIP): downloads stay admin-only."""
        animation = _animation(project, asset)
        _, client = worker_with_token
        assert client.get(URL.format(animation.pk)).status_code == 403


def test_download_action_lives_in_the_mixin():
    """VO-ZIP-4: the frames zip action is ``AnimationDownloadsMixin.download``."""
    assert animations.AnimationViewSet.download is animation_downloads.AnimationDownloadsMixin.download


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(settings):
    """One zip slot, a 5 s idle time and an injected monotonic clock for ``zip_stream``."""
    settings.SETHLANS_MAX_CONCURRENT_ZIP_DOWNLOADS = 1
    settings.SETHLANS_ZIP_IDLE_SECONDS = 5
    fake = _Clock()
    with mock.patch.object(zip_stream, 'time', SimpleNamespace(monotonic=fake, localtime=time.localtime)):
        yield fake


class TestSlowChecks:

    def _slow(self, clock, then=None):
        real = animation_downloads.readable_file

        def check(path):
            clock.now += 10
            if then:
                then()
            return real(path)
        return mock.patch.object(animation_downloads, 'readable_file', side_effect=check)

    def test_lease_is_renewed_after_the_checks(self, admin_client, project, asset, media, clock):
        """VO-ZIP-3 (security review): checks longer than the idle time do not let the next download take the slot."""
        animation = _animation(project, asset)
        _jobs(animation, media, [1])
        with self._slow(clock):
            resp = admin_client.get(URL.format(animation.pk))
        assert SLOTS.take() is None
        assert _zip(resp).namelist() == ['frame_0001.png']

    def test_lease_expired_during_the_checks_is_429(self, admin_client, project, asset, media, clock):
        """VO-ZIP-3 (security review): a slot reused while the frames were checked answers 429, never an empty 200."""
        animation = _animation(project, asset)
        _jobs(animation, media, [1])
        other = []
        with self._slow(clock, then=lambda: other.append(SLOTS.take())):
            resp = admin_client.get(URL.format(animation.pk))
        assert other[0] is not None
        other[0].give_back()
        assert (resp.status_code, resp.data) == (429, {'error': ZIP_BUSY})
