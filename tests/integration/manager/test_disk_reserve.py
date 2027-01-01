# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Uploads leave room on the manager's disk: refused by Waitress, refused or stopped by Django, sent again later."""
import pytest
import requests
from django.core.files.uploadedfile import SimpleUploadedFile

from sethlans_manager import disk_reserve, upload_auth
from sethlans_worker_agent import keep_sending, room_question
from workers.models import Asset, Job

from ._upload_gate_listener import OUTPUT, SECONDS, Listener, upload
from .scene_helpers import ASSETS_URL, SCENES, files_under
from .test_waitress_body_limits import EXPECT, LARGE, _read_all, _statuses
from .worker_write_race_helpers import JOBS_URL, create_claimed_job, png_upload

FULL, FREE = 0, 1024 ** 5


@pytest.fixture
def free(monkeypatch):
    """The free bytes, look by look; the last value stays."""
    values = [FREE]
    monkeypatch.setattr(disk_reserve, 'free_bytes', lambda _folder: values.pop(0) if len(values) > 1 else values[0])
    return values


@pytest.fixture
def listener(monkeypatch):
    monkeypatch.setattr(upload_auth, 'judge_headers', lambda path, headers: (None, None))
    running = Listener()
    yield running
    running.stop()


class TestWaitress:
    def test_refused_from_the_headers(self, listener, free):
        """No byte of a body without room is asked for, and the app never runs."""
        free[:] = [FULL]
        with listener.connect() as sock:
            sock.sendall(upload(EXPECT))
            answer = _read_all(sock)
        assert _statuses(answer) == [507]
        assert b'"disk_full"' in answer and b'Retry-After: 60' in answer
        assert listener.calls == []

    @pytest.mark.parametrize('length', [LARGE, None], ids=['length', 'chunked'])
    def test_stopped_when_the_disk_fills_up_on_the_way(self, listener, free, monkeypatch, length):
        """Uploads that run together, or one of unknown size, end at the reserve."""
        monkeypatch.setattr(disk_reserve, 'CHECK_STEP', 64 * 1024)
        monkeypatch.setattr(disk_reserve, '_same_disk', lambda *_folders: True)  # one look each time
        free[:] = [FREE, FREE, FULL]
        half = b'x' * (LARGE // 2)
        with listener.connect() as sock:
            sock.sendall(upload(length=length) + (half if length else b'%x\r\n' % LARGE + half))
            assert _statuses(_read_all(sock)) == [507]
        assert listener.calls == []

    @pytest.mark.parametrize('room, seconds, learned', [(FULL, SECONDS, (True, 60)), (FREE, 0.2, (False, None))],
                             ids=['full', 'room-again'])
    def test_a_worker_asks_why_its_upload_broke_off(self, listener, free, monkeypatch, room, seconds, learned):
        """A worker that is still sending mostly sees only the closed connection; it asks again without the file."""
        monkeypatch.setattr(room_question, 'TIMEOUT_SECONDS', (SECONDS, seconds))
        free[:] = [room]
        sent = requests.Request('POST', f'http://127.0.0.1:{listener.port}{OUTPUT}',
                                files={'output_file': ('a.png', b'x' * LARGE)}).prepare()
        again = keep_sending.after_error(requests.exceptions.ConnectionError('broken off', request=sent))
        assert (again.full, again.asked) == learned
        assert listener.calls == []


@pytest.mark.django_db
class TestDjango:
    def _scene(self, client, project, size=0):
        data = (SCENES / 's45.blend').read_bytes() + b'\0' * size
        return client.post(ASSETS_URL, {'name': 'scene', 'project': str(project.pk),
                                        'blend_file': SimpleUploadedFile('scene.blend', data)}, format='multipart')

    @pytest.mark.parametrize('looks', [[FULL], [FREE, FULL]], ids=['before', 'on-the-way'])
    def test_a_scene_without_room_leaves_nothing(self, csrf_client, project, scene_roots, free, monkeypatch, looks):
        """Through the browser's path, where the CSRF check parses the body; a clear sentence, and no file stays."""
        monkeypatch.setattr(disk_reserve, 'CHECK_STEP', 64 * 1024)
        free[:] = looks
        refused = self._scene(csrf_client, project, size=256 * 1024)
        assert (refused.status_code, refused.data['code'], refused.headers['Retry-After']) == (507, 'disk_full', '60')
        assert 'free some space' in refused.data['detail']
        assert not Asset.objects.exists()
        assert [files_under(root) for root in scene_roots] == [[] for _ in scene_roots]
        free[:] = [FREE]
        assert self._scene(csrf_client, project).status_code == 201

    def test_a_worker_sends_its_picture_again(self, admin_client, worker_with_token, asset, free, settings, tmp_path):
        """A refused picture changes nothing of the job: it is still the worker's, and the next upload counts."""
        settings.MEDIA_ROOT = str(tmp_path / 'media')
        worker, client = worker_with_token
        job_id = create_claimed_job(admin_client, worker, client, asset, 'full-disk')
        before = Job.objects.values().get(pk=job_id)
        url = f'{JOBS_URL}{job_id}/upload_output/'
        free[:] = [FULL]
        assert client.post(url, {'output_file': png_upload()}, format='multipart').status_code == 507
        assert Job.objects.values().get(pk=job_id) == before
        free[:] = [FREE]
        assert client.post(url, {'output_file': png_upload()}, format='multipart').status_code == 200
