# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Scene uploads stream to disk and are hashed on the way (Blender scenes
SC-UP-2, #269).

``HashingTemporaryFileUploadHandler`` is Django's
``TemporaryFileUploadHandler``: every file goes to a temporary file in
``settings.FILE_UPLOAD_TEMP_DIR`` (``<manager data>/upload-tmp``, on the
same volume as ``SCENE_ROOT``, so storing the scene is a rename). Each
chunk also feeds a SHA-256, so the finished ``TemporaryUploadedFile``
carries ``sha256`` (lowercase hex) without a second read.
``AssetViewSet.initialize_request`` installs it on the Django request
before DRF wraps it, so the CSRF check of ``SessionAuthentication``,
which reads ``request.POST``, already parses with it.

The folder is created here when it is missing (a management command or a
test has no server start to create it); the start sweep empties it
(SC-UP-10).
"""
import hashlib
import os

from django.conf import settings
from django.core.files.uploadhandler import TemporaryFileUploadHandler


class HashingTemporaryFileUploadHandler(TemporaryFileUploadHandler):
    """Streams each uploaded file to ``FILE_UPLOAD_TEMP_DIR`` and hashes it with SHA-256."""

    def new_file(self, *args, **kwargs):
        folder = settings.FILE_UPLOAD_TEMP_DIR
        if folder:
            os.makedirs(folder, exist_ok=True)
        self._sha256 = hashlib.sha256()
        super().new_file(*args, **kwargs)

    def receive_data_chunk(self, raw_data, start):
        self._sha256.update(raw_data)
        return super().receive_data_chunk(raw_data, start)

    def file_complete(self, file_size):
        uploaded = super().file_complete(file_size)
        uploaded.sha256 = self._sha256.hexdigest()
        return uploaded
