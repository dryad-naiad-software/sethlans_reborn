# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for render_settings validation utilities, magic-bytes
checking, and image assembler format configuration.
"""

import io

import pytest

from workers.constants import RenderSettings
from workers.image_assembler import _get_format_config


# ---- validate_render_settings ----

class TestValidateRenderSettings:

    def _validate(self, settings):
        from workers.serializers.validation_utils import validate_render_settings
        return validate_render_settings(settings)

    def test_valid_format(self):
        result = self._validate({RenderSettings.IMAGE_FILE_FORMAT: 'JPEG'})
        assert result[RenderSettings.IMAGE_FILE_FORMAT] == 'JPEG'

    def test_invalid_format_raises(self):
        from rest_framework.exceptions import ValidationError
        with pytest.raises(ValidationError, match="Invalid output format"):
            self._validate({RenderSettings.IMAGE_FILE_FORMAT: 'GIF'})

    def test_valid_quality(self):
        result = self._validate({RenderSettings.IMAGE_QUALITY: 90})
        assert result[RenderSettings.IMAGE_QUALITY] == 90

    def test_quality_boundary_low(self):
        result = self._validate({RenderSettings.IMAGE_QUALITY: 1})
        assert result[RenderSettings.IMAGE_QUALITY] == 1

    def test_quality_boundary_high(self):
        result = self._validate({RenderSettings.IMAGE_QUALITY: 100})
        assert result[RenderSettings.IMAGE_QUALITY] == 100

    def test_quality_too_low_raises(self):
        from rest_framework.exceptions import ValidationError
        with pytest.raises(ValidationError, match="JPEG quality"):
            self._validate({RenderSettings.IMAGE_QUALITY: 0})

    def test_quality_too_high_raises(self):
        from rest_framework.exceptions import ValidationError
        with pytest.raises(ValidationError, match="JPEG quality"):
            self._validate({RenderSettings.IMAGE_QUALITY: 101})

    def test_quality_not_int_raises(self):
        from rest_framework.exceptions import ValidationError
        with pytest.raises(ValidationError, match="JPEG quality"):
            self._validate({RenderSettings.IMAGE_QUALITY: 90.5})

    def test_valid_color_depth_16(self):
        result = self._validate({RenderSettings.IMAGE_COLOR_DEPTH: '16'})
        assert result[RenderSettings.IMAGE_COLOR_DEPTH] == '16'

    def test_valid_color_depth_32(self):
        # 32 alone would be checked against the default PNG (#243).
        settings = {
            RenderSettings.IMAGE_FILE_FORMAT: 'OPEN_EXR',
            RenderSettings.IMAGE_COLOR_DEPTH: '32',
        }
        result = self._validate(settings)
        assert result[RenderSettings.IMAGE_COLOR_DEPTH] == '32'

    def test_invalid_color_depth_raises(self):
        # '8' is valid for PNG since #243; '64' is valid for no format.
        from rest_framework.exceptions import ValidationError
        with pytest.raises(ValidationError, match="Color depth"):
            self._validate({RenderSettings.IMAGE_COLOR_DEPTH: '64'})

    def test_none_settings_returns_none(self):
        assert self._validate(None) is None

    def test_empty_dict_returns_empty(self):
        assert self._validate({}) == {}

    def test_no_format_keys_passes(self):
        result = self._validate({RenderSettings.RESOLUTION_X: 1920})
        assert result == {RenderSettings.RESOLUTION_X: 1920}


# ---- validate_output_pattern_extension ----

class TestValidateOutputPatternExtension:

    def _validate(self, data):
        from workers.serializers.validation_utils import validate_output_pattern_extension
        validate_output_pattern_extension(data)

    def test_matching_png_passes(self):
        self._validate({
            'output_file_pattern': 'render_####.png',
            'render_settings': {RenderSettings.IMAGE_FILE_FORMAT: 'PNG'},
        })

    def test_matching_jpeg_passes(self):
        self._validate({
            'output_file_pattern': 'render_####.jpg',
            'render_settings': {RenderSettings.IMAGE_FILE_FORMAT: 'JPEG'},
        })

    def test_mismatched_extension_raises(self):
        from rest_framework.exceptions import ValidationError
        with pytest.raises(ValidationError, match="does not match"):
            self._validate({
                'output_file_pattern': 'render_####.png',
                'render_settings': {RenderSettings.IMAGE_FILE_FORMAT: 'JPEG'},
            })

    def test_no_pattern_passes(self):
        self._validate({
            'render_settings': {RenderSettings.IMAGE_FILE_FORMAT: 'JPEG'},
        })

    def test_no_format_defaults_to_png(self):
        self._validate({
            'output_file_pattern': 'render_####.png',
            'render_settings': {},
        })

    def test_default_format_mismatched_raises(self):
        from rest_framework.exceptions import ValidationError
        with pytest.raises(ValidationError, match="does not match"):
            self._validate({
                'output_file_pattern': 'render_####.jpg',
                'render_settings': {},
            })


# ---- Upload helpers: _check_exr_hdr_magic ----

class TestCheckExrHdrMagic:

    def _check(self, data):
        from workers.views.upload_helpers import _check_exr_hdr_magic
        return _check_exr_hdr_magic(io.BytesIO(data))

    def test_exr_magic_bytes(self):
        data = b'\x76\x2f\x31\x01' + b'\x00' * 12
        assert self._check(data) == 'exr'

    def test_hdr_radiance_magic(self):
        data = b'#?RADIANCE' + b'\x00' * 6
        assert self._check(data) == 'hdr'

    def test_hdr_rgbe_magic(self):
        data = b'#?RGBE' + b'\x00' * 10
        assert self._check(data) == 'hdr'

    def test_png_magic_returns_none(self):
        data = b'\x89PNG\r\n\x1a\n' + b'\x00' * 8
        assert self._check(data) is None

    def test_empty_returns_none(self):
        assert self._check(b'') is None

    def test_file_position_reset(self):
        from workers.views.upload_helpers import _check_exr_hdr_magic
        f = io.BytesIO(b'\x76\x2f\x31\x01' + b'\x00' * 12)
        f.seek(5)
        _check_exr_hdr_magic(f)
        assert f.tell() == 0


# ---- Image assembler _get_format_config ----

class TestGetFormatConfig:

    @pytest.mark.parametrize('settings, expected', [
        ({}, ('PNG', '.png')),
        ({RenderSettings.IMAGE_FILE_FORMAT: 'TARGA'}, ('TGA', '.tga')),
        ({RenderSettings.IMAGE_FILE_FORMAT: 'JPEG'}, ('JPEG', '.jpg')),
    ], ids=['default-png', 'targa', 'jpeg'])
    def test_format_and_extension(self, settings, expected):
        """The joined picture has the render's own format; PNG when none is set."""
        assert _get_format_config(settings)[:2] == expected

    @pytest.mark.parametrize('quality, expected', [(None, 90), (75, 75), (-5, 1), (200, 100)])
    def test_jpeg_quality_is_kept_within_1_to_100(self, quality, expected):
        """A JPEG has the render's quality, 90 when none is set."""
        settings = {RenderSettings.IMAGE_FILE_FORMAT: 'JPEG'}
        if quality is not None:
            settings[RenderSettings.IMAGE_QUALITY] = quality
        assert _get_format_config(settings)[2] == expected
