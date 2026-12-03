# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared pieces of the Blender scenes chunk 2 integration tests.

Not a test module. ``scene_roots`` points ``SCENE_ROOT``,
``FILE_UPLOAD_TEMP_DIR`` and ``MEDIA_ROOT`` at per-test folders.
``csrf_client`` is a session-logged-in ``APIClient`` that enforces CSRF,
as the browser's requests are (SC-UP-2). ``scene_asset`` makes an asset
row with chosen scene columns through the ORM.
"""
import hashlib
from pathlib import Path

import pytest
from django.core.files.base import ContentFile
from django.middleware.csrf import _get_new_csrf_string
from rest_framework.test import APIClient

from workers.models import Asset

REPO_ROOT = Path(__file__).resolve().parents[3]
SCENES = REPO_ROOT / 'tests' / 'assets' / 'scenes'
ASSETS_URL = '/api/assets/'
STUB_BLEND = b'BLENDER-v405' + b'\x00' * 52


@pytest.fixture
def scene_roots(settings, tmp_path):
    """``(SCENE_ROOT, upload folder)`` of this test; media goes to its own folder too."""
    settings.SCENE_ROOT = tmp_path / 'scenes'
    settings.FILE_UPLOAD_TEMP_DIR = str(tmp_path / 'upload-tmp')
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    return tmp_path / 'scenes', tmp_path / 'upload-tmp'


@pytest.fixture
def csrf_client(admin_user):
    """A session login whose unsafe requests must carry the CSRF token."""
    client = APIClient(enforce_csrf_checks=True)
    assert client.login(username='admin', password='testpass123')
    token = _get_new_csrf_string()
    client.cookies['csrftoken'] = token
    client.credentials(HTTP_X_CSRFTOKEN=token)
    return client


def files_under(folder):
    """Every file below ``folder`` (none when it is missing)."""
    folder = Path(folder)
    return sorted(path for path in folder.rglob('*') if path.is_file()) if folder.exists() else []


def scene_asset(project, name='SceneAsset', *, kind='blend', status='ready', info=None, sha=True,
                blend_path='', candidates=(), content=STUB_BLEND):
    """An asset row with the given scene columns (saved through ``SceneStorage``)."""
    asset = Asset(
        project=project, name=name, scene_kind=kind, scene_status=status, scene_info=info,
        blend_path=blend_path, blend_candidates=list(candidates),
        scene_sha256=hashlib.sha256(content).hexdigest() if sha else '', scene_size=len(content),
        blend_file=ContentFile(content, name=f'x.{kind}'),
    )
    asset.save()
    if not sha:  # ``scene_fill`` hashes a new file with no hash: clear it as an old row has none
        Asset.objects.filter(pk=asset.pk).update(scene_sha256='')
        asset.refresh_from_db()
    return asset
