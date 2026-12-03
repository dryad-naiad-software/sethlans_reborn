# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Scene uploads through the browser's path (Blender scenes SC-UP-1 to
SC-UP-5, SC-AS, SC-RD-1, test 9; #269).

A session login with CSRF enforced, so the CSRF check parses the upload
with the hashing handler; the real scene reader child reads the chunk 0
fixtures (``tests/assets/scenes``).
"""
import hashlib
import io
import json
import zipfile

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from tests._zstd_support import needs_zstd
from workers.constants_scene import ALREADY_CHOSEN, NOT_A_CANDIDATE, NOT_REPLACEABLE
from workers.models import Asset

from .scene_helpers import ASSETS_URL, SCENES, files_under

pytestmark = pytest.mark.django_db


def _post(client, project, name, data, **extra):
    body = {'name': name.replace('.', '-'), 'project': str(project.pk),
            'blend_file': SimpleUploadedFile(name, data, content_type='application/octet-stream'), **extra}
    return client.post(ASSETS_URL, body, format='multipart')


def _zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buffer.getvalue()


def test_csrf_is_enforced_on_the_upload(csrf_client, project, scene_roots):
    """SC-UP-2: the session's CSRF check runs (and parses the body) before the view."""
    csrf_client.credentials()  # no token header
    resp = _post(csrf_client, project, 'scene.blend', (SCENES / 's45.blend').read_bytes())
    assert resp.status_code == 403
    assert files_under(scene_roots[0]) == []


def test_a_blend_is_hashed_read_and_stored_by_its_kind(csrf_client, project, scene_roots):
    """SC-UP-1/2/3, SC-RD-1: 201, ``ready``, the file's SHA-256, stored as ``<uuid>/<hex8>.blend``."""
    data = (SCENES / 's45.blend').read_bytes()
    resp = _post(csrf_client, project, 'My Scene.BLEND', data)
    assert resp.status_code == 201, resp.data
    assert 'blend_file' not in resp.data  # write-only, no URL
    assert resp.data['scene_status'] == 'ready', resp.data['scene_error']
    assert resp.data['scene_sha256'] == hashlib.sha256(data).hexdigest()
    assert (resp.data['scene_kind'], resp.data['scene_size'], resp.data['file_name']) == (
        'blend', len(data), 'My Scene.BLEND')
    expected = json.loads((SCENES / 's45.json').read_text(encoding='utf-8'))['s45.blend']
    info = resp.data['scene_info']
    assert {key: info[key] for key in expected} == expected
    stored = files_under(scene_roots[0])
    assert [path.relative_to(scene_roots[0]).parts[0] for path in stored] == [str(project.pk)]
    assert stored[0].suffix == '.blend' and stored[0].read_bytes() == data
    assert files_under(scene_roots[1]) == []  # renamed out of upload-tmp


def test_a_zip_with_one_blend_is_chosen_and_read(csrf_client, project, scene_roots):
    """SC-UP-4/5: the one candidate is chosen automatically; the zip is stored as ``.zip``."""
    data = _zip({'shots/s45.blend': (SCENES / 's45.blend').read_bytes(), 'tex/a.png': b'png',
                 'shots/s45.blend1': b'backup'})
    resp = _post(csrf_client, project, 'pack.zip', data)
    assert resp.status_code == 201, resp.data
    assert (resp.data['scene_kind'], resp.data['blend_path'], resp.data['scene_status']) == (
        'zip', 'shots/s45.blend', 'ready')
    assert resp.data['blend_candidates'] == ['shots/s45.blend']
    assert resp.data['scene_info']['scene_name'] == 'Shot'
    assert files_under(scene_roots[0])[0].suffix == '.zip'


@needs_zstd
def test_several_blends_wait_for_choose_blend(csrf_client, project, scene_roots):
    """SC-UP-5: ``choose`` with candidates; choose-blend reads it (JSON); again 409; bad bodies 400."""
    resp = _post(csrf_client, project, 's50z.zip', (SCENES / 's50z.zip').read_bytes())
    assert resp.status_code == 201, resp.data
    assert (resp.data['scene_status'], resp.data['blend_path'], resp.data['scene_info']) == ('choose', '', None)
    assert resp.data['blend_candidates'] == ['lib/props.blend', 'other.blend', 's50.blend']
    url = f"{ASSETS_URL}{resp.data['id']}/choose-blend/"

    wrong = csrf_client.post(url, {'blend_path': 'tex/red.png'}, format='json')
    assert (wrong.status_code, wrong.data) == (400, {'blend_path': [NOT_A_CANDIDATE]})
    extra = csrf_client.post(url, {'blend_path': 's50.blend', 'x': 1}, format='json')
    assert extra.status_code == 400 and 'non_field_errors' in extra.data

    chosen = csrf_client.post(url, {'blend_path': 's50.blend'}, format='json')
    assert chosen.status_code == 200, chosen.data
    assert (chosen.data['scene_status'], chosen.data['blend_path']) == ('ready', 's50.blend')
    assert chosen.data['scene_info']['engine_choice'] == 'BLENDER_EEVEE_NEXT'

    again = csrf_client.post(url, {'blend_path': 'other.blend'}, format='json')
    assert (again.status_code, again.data) == (409, {'blend_path': [ALREADY_CHOSEN]})
    assert Asset.objects.get(pk=resp.data['id']).blend_path == 's50.blend'


def test_blend_path_on_create_picks_the_candidate(csrf_client, project, scene_roots):
    """SC-UP-5: the optional create field must equal a candidate."""
    good = _post(csrf_client, project, 'a.zip', (SCENES / 's50z.zip').read_bytes(), blend_path='other.blend')
    assert (good.status_code, good.data['scene_status'], good.data['blend_path']) == (201, 'ready', 'other.blend')
    bad = _post(csrf_client, project, 'b.zip', (SCENES / 's50z.zip').read_bytes(), blend_path='nope.blend')
    assert (bad.status_code, bad.data) == (400, {'blend_path': [NOT_A_CANDIDATE]})


def test_a_patch_with_a_file_is_refused(csrf_client, project, scene_roots):
    """SC-UP-3: the scene file is never replaced."""
    resp = _post(csrf_client, project, 'scene.blend', (SCENES / 's50.blend').read_bytes())
    patch = csrf_client.patch(f"{ASSETS_URL}{resp.data['id']}/", {
        'blend_file': SimpleUploadedFile('new.blend', (SCENES / 's45.blend').read_bytes())}, format='multipart')
    assert (patch.status_code, patch.data) == (400, {'blend_file': [NOT_REPLACEABLE]})


def test_a_failed_read_is_read_again(csrf_client, project, scene_roots, monkeypatch):
    """SC-UP-5, SC-RD-2: a busy read is ``failed`` (201, never 500); read-scene reads it; then 409."""
    from workers.services.scene_info import runner, upload
    real = upload.read_scene
    monkeypatch.setattr(upload, 'read_scene', lambda *args: runner.ReadResult(None, runner.BUSY))
    resp = _post(csrf_client, project, 'scene.blend', (SCENES / 's50c.blend').read_bytes())
    assert (resp.status_code, resp.data['scene_status'], resp.data['scene_error']) == (
        201, 'failed', runner.BUSY)
    monkeypatch.setattr(upload, 'read_scene', real)
    url = f"{ASSETS_URL}{resp.data['id']}/read-scene/"
    again = csrf_client.post(url)
    assert (again.status_code, again.data['scene_status'], again.data['scene_error']) == (200, 'ready', '')
    assert again.data['scene_info']['cycles_samples'] == 64
    assert csrf_client.post(url).status_code == 409
