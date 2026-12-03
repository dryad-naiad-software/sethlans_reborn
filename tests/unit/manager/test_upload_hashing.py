# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Scene uploads stream to disk and are hashed on the way; scene files have no
URL (Blender scenes SC-UP-2, SC-UP-3, test 8, #269).
"""
import hashlib
import os

import pytest
from django.conf import settings as django_settings
from django.core.files.uploadedfile import TemporaryUploadedFile
from django.test import RequestFactory

from workers.storage import NO_URL, SceneStorage
from workers.upload_hashing import HashingTemporaryFileUploadHandler


@pytest.fixture
def upload_tmp(settings, tmp_path):
    folder = tmp_path / 'upload-tmp'
    settings.FILE_UPLOAD_TEMP_DIR = str(folder)
    return folder


def _files(body):
    request = RequestFactory().post('/api/assets/', {'name': 'a', 'blend_file': _named(body)})
    request.upload_handlers = [HashingTemporaryFileUploadHandler(request)]
    return request.FILES


def _named(body):
    from django.core.files.uploadedfile import SimpleUploadedFile
    return SimpleUploadedFile('scene.blend', body)


def test_a_3_mb_upload_is_a_hashed_temporary_file_under_upload_tmp(upload_tmp):
    """#269, SC-UP-2: never held in memory; the digest is hashlib's of the body; the folder is made when missing."""
    body = os.urandom(3 * 1024 * 1024)
    uploaded = _files(body)['blend_file']
    try:
        assert isinstance(uploaded, TemporaryUploadedFile)
        assert os.path.dirname(uploaded.temporary_file_path()) == str(upload_tmp)
        assert uploaded.sha256 == hashlib.sha256(body).hexdigest()
        assert uploaded.size == len(body)
    finally:
        uploaded.close()


def test_a_small_upload_also_goes_to_disk(upload_tmp):
    uploaded = _files(b'BLENDER-v405')['blend_file']
    try:
        assert isinstance(uploaded, TemporaryUploadedFile)
        assert uploaded.sha256 == hashlib.sha256(b'BLENDER-v405').hexdigest()
    finally:
        uploaded.close()


def test_the_memory_threshold_is_django_s_default_again():
    """#269: ``FILE_UPLOAD_MAX_MEMORY_SIZE`` is 2.5 MB; the output cap is its own 10 GiB constant."""
    from workers.views.upload_helpers import MAX_UPLOAD_SIZE
    assert django_settings.FILE_UPLOAD_MAX_MEMORY_SIZE == 2_621_440
    assert MAX_UPLOAD_SIZE == 10 * 1024 ** 3


def test_scene_storage_follows_scene_root_and_has_no_url(settings, tmp_path):
    """SC-UP-3: read from ``SCENE_ROOT`` when used; ``url()`` raises; no constructor arguments in migrations."""
    settings.SCENE_ROOT = tmp_path / 'scenes'
    storage = SceneStorage()
    assert storage.location == os.path.abspath(tmp_path / 'scenes')
    assert storage.path('p/x.blend') == os.path.join(os.path.abspath(tmp_path / 'scenes'), 'p', 'x.blend')
    with pytest.raises(ValueError, match=NO_URL):
        storage.url('p/x.blend')
    assert storage.deconstruct() == ('workers.storage.SceneStorage', (), {})
