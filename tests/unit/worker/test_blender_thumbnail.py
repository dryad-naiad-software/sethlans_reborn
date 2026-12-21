# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Unit tests for the blender_thumbnail module.

Tests thumbnail render_settings construction, resolution scaling,
output pattern generation, and graceful failure handling.
"""
import os

import pytest

from sethlans_worker_agent.blender_thumbnail import (
    _round_even,
    _build_thumbnail_settings,
    _build_thumbnail_output_pattern,
    render_exr_hdr_thumbnail,
)


@pytest.mark.parametrize('value, even', [(480, 480), (479, 480), (479.5, 480), (3, 4)])
def test_round_even(value, even):
    assert _round_even(value) == even


class TestBuildThumbnailSettings:

    @pytest.mark.parametrize('size, thumb', [
        ((1920, 1080), (480, 270)),  # the usual case
        ((200, 100), (256, 128)),    # widened to the 256 px floor
        ((300, 300), (300, 300)),    # between 256 and 480: kept
        ((3840, 2160), (480, 270)),  # capped at 480 px
        ((1920, 803), (480, 200)),   # 200.75 rounds to an even 200
    ])
    def test_resolution_scaling(self, size, thumb):
        result = _build_thumbnail_settings({'render.resolution_x': size[0], 'render.resolution_y': size[1]}, 'CYCLES')
        assert (result['render.resolution_x'], result['render.resolution_y']) == thumb
        assert result['render.resolution_percentage'] == 100

    def test_eevee_no_samples_override(self):
        """EEVEE engine should not include cycles.samples."""
        result = _build_thumbnail_settings({'render.resolution_x': 1920, 'render.resolution_y': 1080},
                                           'BLENDER_EEVEE_NEXT')
        assert 'cycles.samples' not in result

    def test_does_not_inherit_primary_settings(self):
        """Thumbnail settings must not carry over EXR-specific keys."""
        settings = {
            'render.resolution_x': 1920, 'render.resolution_y': 1080,
            'render.image_settings.file_format': 'OPEN_EXR', 'render.image_settings.color_depth': '32',
            'render.image_settings.quality': 90, 'cycles.samples': 512,
        }
        result = _build_thumbnail_settings(settings, 'CYCLES')
        assert result['render.image_settings.file_format'] == 'PNG'
        assert result['render.image_settings.color_depth'] == '8'
        assert result['cycles.samples'] == 32
        assert 'render.image_settings.quality' not in result


class TestBuildThumbnailOutputPattern:

    def test_exr_to_thumb_png(self):
        pattern = os.path.join('output', 'my_render_####.exr')
        result = _build_thumbnail_output_pattern(pattern)
        assert result.endswith('thumb_my_render_####.png')
        assert 'output' in result

    def test_hdr_to_thumb_png(self):
        pattern = os.path.join('output', 'scene_####.hdr')
        result = _build_thumbnail_output_pattern(pattern)
        assert result.endswith('thumb_scene_####.png')

    def test_preserves_directory(self):
        pattern = os.path.join('worker', 'output', 'tile_####.exr')
        result = _build_thumbnail_output_pattern(pattern)
        dirname = os.path.dirname(result)
        expected_dir = os.path.join('worker', 'output')
        assert dirname == expected_dir


class TestRenderExrHdrThumbnail:

    def test_returns_none_on_subprocess_failure(self, mocker, tmp_path):
        """Thumbnail pass failure returns None (graceful degradation)."""
        mocker.patch(
            'sethlans_worker_agent.config.WORKER_TEMP_DIR',
            str(tmp_path / 'temp')
        )
        mocker.patch(
            'sethlans_worker_agent.config.WORKER_ROOT',
            str(tmp_path)
        )
        mocker.patch(
            'sethlans_worker_agent.blender_thumbnail'
            '.generate_render_config_script',
            return_value='import bpy'
        )
        mocker.patch(
            'sethlans_worker_agent.system_monitor.detect_gpu_devices',
            return_value=[]
        )

        mock_proc = mocker.Mock()
        mock_proc.wait.return_value = 1
        mock_proc.stdout = mocker.Mock()
        mock_proc.stdout.readline = mocker.Mock(return_value='')
        mock_proc.stdout.close = mocker.Mock()
        mock_proc.stderr = mocker.Mock()
        mock_proc.stderr.readline = mocker.Mock(return_value='')
        mock_proc.stderr.close = mocker.Mock()
        mocker.patch('subprocess.Popen', return_value=mock_proc)

        job_data = {
            'id': 99,
            'scene_guard': False,
            'render_engine': 'CYCLES',
            'render_device': 'CPU',
            'render_settings': {
                'render.resolution_x': 1920,
                'render.resolution_y': 1080,
                'render.image_settings.file_format': 'OPEN_EXR',
            },
        }
        result = render_exr_hdr_thumbnail(
            job_data,
            str(tmp_path / 'blender'),
            str(tmp_path / 'scene.blend'),
            1,
            str(tmp_path / 'output' / 'render_####.exr'),
            None,
        )
        assert result is None

    def test_returns_path_on_success(self, mocker, tmp_path):
        """Successful thumbnail pass returns the file path."""
        mocker.patch(
            'sethlans_worker_agent.config.WORKER_TEMP_DIR',
            str(tmp_path / 'temp')
        )
        mocker.patch(
            'sethlans_worker_agent.config.WORKER_ROOT',
            str(tmp_path)
        )
        mocker.patch(
            'sethlans_worker_agent.blender_thumbnail'
            '.generate_render_config_script',
            return_value='import bpy'
        )
        mocker.patch(
            'sethlans_worker_agent.system_monitor.detect_gpu_devices',
            return_value=[]
        )

        mock_proc = mocker.Mock()
        mock_proc.wait.return_value = 0
        mock_proc.stdout = mocker.Mock()
        mock_proc.stdout.readline = mocker.Mock(return_value='')
        mock_proc.stdout.close = mocker.Mock()
        mock_proc.stderr = mocker.Mock()
        mock_proc.stderr.readline = mocker.Mock(return_value='')
        mock_proc.stderr.close = mocker.Mock()
        mocker.patch('subprocess.Popen', return_value=mock_proc)

        # Create the expected output file
        out_dir = tmp_path / 'output'
        out_dir.mkdir(parents=True)
        thumb_file = out_dir / 'thumb_render_0001.png'
        thumb_file.write_bytes(b'PNG fake')

        job_data = {
            'id': 99,
            'scene_guard': False,
            'render_engine': 'CYCLES',
            'render_device': 'CPU',
            'render_settings': {
                'render.resolution_x': 1920,
                'render.resolution_y': 1080,
            },
        }
        result = render_exr_hdr_thumbnail(
            job_data,
            str(tmp_path / 'blender'),
            str(tmp_path / 'scene.blend'),
            1,
            str(out_dir / 'render_####.exr'),
            None,
        )
        assert result is not None
        assert 'thumb_render_0001.png' in result

    def test_gpu_index_passed_to_config_script(self, mocker, tmp_path):
        """GPU index from primary render is passed to thumbnail config."""
        mocker.patch(
            'sethlans_worker_agent.config.WORKER_TEMP_DIR',
            str(tmp_path / 'temp')
        )
        mocker.patch(
            'sethlans_worker_agent.config.WORKER_ROOT',
            str(tmp_path)
        )
        mocker.patch(
            'sethlans_worker_agent.system_monitor.detect_gpu_devices',
            return_value=['CUDA']
        )

        mock_gen = mocker.patch(
            'sethlans_worker_agent.blender_thumbnail'
            '.generate_render_config_script',
            return_value='import bpy'
        )

        mock_proc = mocker.Mock()
        mock_proc.wait.return_value = 1
        mock_proc.stdout = mocker.Mock()
        mock_proc.stdout.readline = mocker.Mock(return_value='')
        mock_proc.stdout.close = mocker.Mock()
        mock_proc.stderr = mocker.Mock()
        mock_proc.stderr.readline = mocker.Mock(return_value='')
        mock_proc.stderr.close = mocker.Mock()
        mocker.patch('subprocess.Popen', return_value=mock_proc)

        job_data = {
            'id': 99,
            'scene_guard': False,
            'render_engine': 'CYCLES',
            'render_device': 'GPU',
            'render_settings': {
                'render.resolution_x': 1920,
                'render.resolution_y': 1080,
            },
        }
        render_exr_hdr_thumbnail(
            job_data,
            str(tmp_path / 'blender'),
            str(tmp_path / 'scene.blend'),
            1,
            str(tmp_path / 'output' / 'render_####.exr'),
            'slot',  # the job's reservation
        )
        # Verify generate_render_config_script was called with the reservation
        call_kwargs = mock_gen.call_args
        assert call_kwargs[1]['reservation'] == 'slot'

    def test_exception_returns_none(self, mocker, tmp_path):
        """Any exception in thumbnail pass returns None."""
        mocker.patch(
            'sethlans_worker_agent.config.WORKER_TEMP_DIR',
            str(tmp_path / 'temp')
        )
        mocker.patch(
            'sethlans_worker_agent.config.WORKER_ROOT',
            str(tmp_path)
        )
        mocker.patch(
            'sethlans_worker_agent.blender_thumbnail'
            '.generate_render_config_script',
            side_effect=RuntimeError("script gen error")
        )
        mocker.patch(
            'sethlans_worker_agent.system_monitor.detect_gpu_devices',
            return_value=[]
        )

        job_data = {
            'id': 99,
            'scene_guard': False,
            'render_engine': 'CYCLES',
            'render_device': 'CPU',
            'render_settings': {},
        }
        result = render_exr_hdr_thumbnail(
            job_data,
            str(tmp_path / 'blender'),
            str(tmp_path / 'scene.blend'),
            1,
            str(tmp_path / 'output' / 'render_####.exr'),
            None,
        )
        assert result is None
