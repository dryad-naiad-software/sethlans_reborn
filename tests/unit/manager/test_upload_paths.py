# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for manager/workers/models/upload_paths.py.

All instance objects are mocks — no Django DB access.  Every path is under
the project's full-uuid folder (video-output VO-DEL-1).
"""

import re
import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from workers.models import Animation, AnimationFrame, Project, upload_paths
from workers.models.upload_paths import (
    asset_upload_path,
    job_output_upload_path,
    tiled_job_output_upload_path,
    animation_frame_output_upload_path,
    animation_video_upload_path,
    project_media_dir,
    thumbnail_upload_path,
)


PROJECT_DIR = "assets/12345678-1234-5678-1234-567812345678/"  # ``fake_project_id``, VO-DEL-1
MIGRATION_NAMES = (
    'asset_upload_path', 'job_output_upload_path', 'tiled_job_output_upload_path',
    'animation_frame_output_upload_path', 'animation_video_upload_path', 'thumbnail_upload_path',
)


class TestAssetUploadPath:
    """Blender scenes SC-UP-3: ``<project uuid>/<hex8>.<scene_kind>`` under SCENE_ROOT."""

    SCENE_DIR = "12345678-1234-5678-1234-567812345678/"

    @pytest.mark.parametrize('kind', ['blend', 'zip'])
    def test_project_uuid_folder_and_kind_extension(self, mock_asset, kind):
        mock_asset.scene_kind = kind
        path = asset_upload_path(mock_asset, "scene.blend")
        assert re.fullmatch(rf"{self.SCENE_DIR}[0-9a-f]{{8}}\.{kind}", path), path

    @pytest.mark.parametrize('client_name', ["archive.zip", "noext", "../../x.exe", "scene.BLEND"])
    def test_client_name_never_sets_the_extension(self, mock_asset, client_name):
        mock_asset.scene_kind = 'blend'
        assert asset_upload_path(mock_asset, client_name).endswith(".blend")

    def test_blank_kind_is_blend(self, mock_asset):
        mock_asset.scene_kind = ''
        assert asset_upload_path(mock_asset, "scene.zip").endswith(".blend")

    def test_generates_unique_segment(self, mock_asset):
        mock_asset.scene_kind = 'blend'
        path1 = asset_upload_path(mock_asset, "file.blend")
        path2 = asset_upload_path(mock_asset, "file.blend")
        # UUID segment should differ
        assert path1 != path2


class TestJobOutputUploadPath:
    def test_standalone_job_path(self, mock_job):
        path = job_output_upload_path(mock_job, "render.png")
        assert path.startswith(PROJECT_DIR + "outputs/")
        assert "render.png" in path
        assert "test-job-001" in path

    def test_animation_job_uses_animation_name(self, mock_job):
        mock_job.animation = MagicMock()
        mock_job.animation.name = "Walk Cycle"
        mock_job.animation.id = 99
        path = job_output_upload_path(mock_job, "frame_0001.png")
        assert "walk-cycle-99" in path
        assert "frame_0001.png" in path

    def test_path_starts_with_assets(self, mock_job):
        path = job_output_upload_path(mock_job, "out.exr")
        assert path.startswith("assets/")


class TestTiledJobOutputUploadPath:
    def test_includes_slugified_name(self, mock_tiled_job):
        path = tiled_job_output_upload_path(
            mock_tiled_job, "final.png"
        )
        assert "tiled-render-" in path
        assert "final.png" in path

    def test_starts_with_assets(self, mock_tiled_job):
        path = tiled_job_output_upload_path(
            mock_tiled_job, "output.png"
        )
        assert path.startswith(PROJECT_DIR + "outputs/")


class TestAnimationFrameOutputUploadPath:
    def test_includes_animation_slug(self, mock_animation_frame):
        path = animation_frame_output_upload_path(
            mock_animation_frame, "frame_0005.png"
        )
        assert "walk-cycle-99" in path
        assert "frame_0005.png" in path

    def test_starts_with_assets(self, mock_animation_frame):
        path = animation_frame_output_upload_path(
            mock_animation_frame, "out.png"
        )
        assert path.startswith(PROJECT_DIR + "outputs/")


class TestThumbnailUploadPath:
    def test_job_thumbnail_path(self, mock_job):
        del mock_job.project  # a Job has no ``project``; its project comes through its asset
        path = thumbnail_upload_path(mock_job, "thumb.png")
        assert path.startswith(PROJECT_DIR + "thumbnails/")
        assert path.endswith(".png")

    def test_tiled_job_thumbnail(self, mock_tiled_job):
        path = thumbnail_upload_path(mock_tiled_job, "t.png")
        assert path.startswith(PROJECT_DIR + "thumbnails/")

    def test_unknown_project_fallback(self):
        """Instance with no project/asset/animation attributes."""
        instance = MagicMock(spec=[])
        instance.name = "orphan"
        instance.pk = "abc"
        path = thumbnail_upload_path(instance, "t.png")
        assert "unknown_project" in path

    def test_uuid_pk_truncated(self, mock_tiled_job):
        mock_tiled_job.pk = uuid.UUID(
            "aaaabbbb-cccc-dddd-eeee-ffffffffffff"
        )
        path = thumbnail_upload_path(mock_tiled_job, "t.png")
        # UUID should be truncated to 8 chars
        assert "aaaabbbb" in path

    def test_extension_defaults_to_png(self, mock_job):
        del mock_job.project  # as in a real Job
        path = thumbnail_upload_path(mock_job, "noext")
        assert path.endswith(".png")


class TestFullProjectUuidFolder:
    """VO-DEL-1: one folder per project, ``assets/<full project uuid>/``, so a project delete removes it whole."""

    @pytest.mark.parametrize('given', [uuid.UUID('12345678-1234-5678-1234-567812345678'),
                                       '12345678-1234-5678-1234-567812345678'.upper()],
                             ids=['uuid', 'upper-case-text'])
    def test_project_media_dir_is_the_canonical_36_character_form(self, given):
        """VO-DEL-1: the folder name is the canonical form, whatever form of the id is given."""
        assert project_media_dir(given) + '/' == PROJECT_DIR

    def test_project_media_dir_refuses_a_non_uuid(self):
        """VO-DEL-1: an old 8-character id is no project id; nothing is built from it."""
        with pytest.raises(ValueError):
            project_media_dir('12345678')

    @pytest.mark.parametrize('build, folder', [
        (lambda animation: animation_video_upload_path(animation, 'v.mp4'), 'outputs/walk-cycle-99/video/'),
        (lambda animation: thumbnail_upload_path(animation, 't.png'), 'thumbnails/'),
        (lambda animation: thumbnail_upload_path(AnimationFrame(animation=animation, frame_number=5), 't.png'),
         'thumbnails/'),
    ], ids=['animation-video', 'animation-thumbnail', 'frame-thumbnail'])
    def test_animation_paths_are_under_the_full_uuid(self, fake_project_id, build, folder):
        """VO-DEL-1: the paths the classes above leave out, on real (unsaved) model instances, so the
        thumbnail's project lookup takes the branch a real Animation or AnimationFrame takes."""
        animation = Animation(id=99, name='Walk Cycle', project=Project(id=fake_project_id))
        assert build(animation).startswith(PROJECT_DIR + folder)

    def test_names_the_migrations_import_still_exist(self):
        """VO-DEL-1: old migrations import six upload_to functions by name; each must stay defined."""
        migrations = Path(upload_paths.__file__).resolve().parent.parent / 'migrations'
        used = set()
        for path in migrations.glob('*.py'):
            used.update(re.findall(r'workers\.models\.upload_paths\.(\w+)', path.read_text(encoding='utf-8')))

        assert set(MIGRATION_NAMES) <= used
        assert sorted(name for name in used if not callable(getattr(upload_paths, name, None))) == []
