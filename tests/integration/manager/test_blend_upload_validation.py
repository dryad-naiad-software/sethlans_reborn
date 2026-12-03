# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for .blend file upload validation on the Asset endpoint.

Fixes #34: No backend validation on .blend file uploads. The
AssetSerializer now validates file extension, size, and magic bytes.
"""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

ASSETS_URL = '/api/assets/'

# Valid .blend file content (starts with BLENDER magic bytes)
VALID_BLEND_CONTENT = b'BLENDER' + b'\x00' * 57


def _upload(admin_client, project, filename, content, content_type=None):
    """POST an asset upload and return the response."""
    ct = content_type or 'application/octet-stream'
    blend_file = SimpleUploadedFile(filename, content, content_type=ct)
    return admin_client.post(
        ASSETS_URL,
        data={
            'name': 'test-asset',
            'project': str(project.pk),
            'blend_file': blend_file,
        },
        format='multipart',
    )


@pytest.mark.django_db
class TestBlendFileExtensionValidation:
    """Reject uploads whose filename does not end with .blend."""

    def test_non_blend_extension_rejected(self, admin_client, project):
        resp = _upload(
            admin_client, project, 'scene.png', VALID_BLEND_CONTENT,
        )
        assert resp.status_code == 400
        assert 'Only .blend or .zip files' in str(resp.data)

    def test_blend_extension_accepted(self, admin_client, project):
        resp = _upload(
            admin_client, project, 'scene.blend', VALID_BLEND_CONTENT,
        )
        assert resp.status_code == 201

    def test_uppercase_blend_extension_accepted(self, admin_client, project):
        resp = _upload(
            admin_client, project, 'scene.BLEND', VALID_BLEND_CONTENT,
        )
        assert resp.status_code == 201

    def test_mixed_case_blend_extension_accepted(
        self, admin_client, project,
    ):
        resp = _upload(
            admin_client, project, 'scene.Blend', VALID_BLEND_CONTENT,
        )
        assert resp.status_code == 201

    def test_no_extension_rejected(self, admin_client, project):
        resp = _upload(
            admin_client, project, 'scenefile', VALID_BLEND_CONTENT,
        )
        assert resp.status_code == 400
        assert 'Only .blend or .zip files' in str(resp.data)

    def test_blend_substring_not_accepted(self, admin_client, project):
        """A filename like 'scene.blend.zip' must be rejected."""
        resp = _upload(
            admin_client, project, 'scene.blend.zip',
            VALID_BLEND_CONTENT,
        )
        assert resp.status_code == 400

    def test_exe_extension_rejected(self, admin_client, project):
        resp = _upload(
            admin_client, project, 'malware.exe', VALID_BLEND_CONTENT,
        )
        assert resp.status_code == 400


@pytest.mark.django_db
class TestBlendFileMagicBytesValidation:
    """Reject files that don't start with BLENDER magic bytes."""

    def test_wrong_magic_bytes_rejected(self, admin_client, project):
        bad_content = b'\x00' * 64
        resp = _upload(
            admin_client, project, 'scene.blend', bad_content,
        )
        assert resp.status_code == 400
        assert 'valid .blend or .zip file' in str(resp.data)

    def test_partial_magic_bytes_rejected(self, admin_client, project):
        partial = b'BLEND' + b'\x00' * 59
        resp = _upload(
            admin_client, project, 'scene.blend', partial,
        )
        assert resp.status_code == 400
        assert 'valid .blend or .zip file' in str(resp.data)

    def test_empty_file_rejected(self, admin_client, project):
        resp = _upload(
            admin_client, project, 'scene.blend', b'',
        )
        assert resp.status_code == 400

    def test_valid_magic_bytes_accepted(self, admin_client, project):
        resp = _upload(
            admin_client, project, 'scene.blend', VALID_BLEND_CONTENT,
        )
        assert resp.status_code == 201


@pytest.mark.django_db
class TestBlendFileSizeValidation:
    """Reject files that exceed the 10 GB asset-specific limit."""

    def test_size_limit_error_message(self, admin_client, project):
        """
        Verify the error message reports the size limit.

        We cannot actually create a 10 GB+ file in tests, so we
        monkeypatch the constant instead.
        """
        from workers.serializers import assets as assets_module
        original = assets_module.MAX_BLEND_FILE_SIZE
        try:
            # Temporarily set limit to 32 bytes
            assets_module.MAX_BLEND_FILE_SIZE = 32
            content = b'BLENDER' + b'\x00' * 57  # 64 bytes
            resp = _upload(
                admin_client, project, 'scene.blend', content,
            )
            assert resp.status_code == 400
            assert 'exceeds' in str(resp.data).lower()
        finally:
            assets_module.MAX_BLEND_FILE_SIZE = original

    def test_file_under_limit_accepted(self, admin_client, project):
        resp = _upload(
            admin_client, project, 'scene.blend', VALID_BLEND_CONTENT,
        )
        assert resp.status_code == 201


class TestUploadCeilingAlignment:
    """Drift guard for GitHub #99 and #260.

    Waitress answers 413 when the body exceeds its
    ``max_request_body_size``, and Caddy and Waitress give the asset
    path the upload limit of ``body_limits``. If either drops below the
    serializer's ``MAX_BLEND_FILE_SIZE``, a legitimate asset upload
    fails at a layer the user can't see. Pin the ordering so the
    serializer is always the active cap.

    ``DATA_UPLOAD_MAX_MEMORY_SIZE`` is the small limit since #260; it
    does not count multipart file data, which the last test pins.
    """

    def test_waitress_ceiling_covers_serializer_ceiling(self):
        from sethlans_manager.waitress_config import (
            DEFAULT_MAX_REQUEST_BODY_SIZE,
        )
        from workers.serializers.assets import MAX_BLEND_FILE_SIZE
        assert DEFAULT_MAX_REQUEST_BODY_SIZE >= MAX_BLEND_FILE_SIZE

    def test_asset_path_limit_covers_serializer_ceiling(self):
        from sethlans_manager.body_limits import body_limit_for_path
        from workers.serializers.assets import MAX_BLEND_FILE_SIZE
        assert body_limit_for_path(ASSETS_URL) >= MAX_BLEND_FILE_SIZE

    @pytest.mark.django_db
    def test_file_larger_than_django_data_limit_accepted(
        self, admin_client, project,
    ):
        from django.conf import settings as django_settings
        size = django_settings.DATA_UPLOAD_MAX_MEMORY_SIZE * 2
        content = b'BLENDER' + b'\x00' * (size - 7)
        resp = _upload(admin_client, project, 'big.blend', content)
        assert resp.status_code == 201, resp.data
