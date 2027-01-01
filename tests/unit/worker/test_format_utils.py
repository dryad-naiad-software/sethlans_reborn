# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Unit tests for the format_utils module.

Tests FORMAT_EXTENSIONS mapping and get_format_and_extension() function.
"""
import pytest

from sethlans_worker_agent.format_utils import (
    FORMAT_EXTENSIONS,
    EXR_HDR_FORMATS,
    get_format_and_extension,
)


def test_format_extensions():
    assert FORMAT_EXTENSIONS == {
        'PNG': '.png',
        'JPEG': '.jpg',
        'OPEN_EXR': '.exr',
        'OPEN_EXR_MULTILAYER': '.exr',
        'TIFF': '.tif',
        'BMP': '.bmp',
        'HDR': '.hdr',
        'TARGA': '.tga',
    }


def test_exr_hdr_formats():
    assert EXR_HDR_FORMATS == {'OPEN_EXR', 'OPEN_EXR_MULTILAYER', 'HDR'}


class TestGetFormatAndExtension:

    def test_returns_png_when_key_missing(self):
        fmt, ext = get_format_and_extension({})
        assert fmt == 'PNG'
        assert ext == '.png'

    def test_returns_png_when_format_unrecognised(self):
        settings = {'render.image_settings.file_format': 'INVALID'}
        fmt, ext = get_format_and_extension(settings)
        assert fmt == 'PNG'
        assert ext == '.png'

    @pytest.mark.parametrize("format_str,expected_ext", [
        ('PNG', '.png'),
        ('JPEG', '.jpg'),
        ('OPEN_EXR', '.exr'),
        ('OPEN_EXR_MULTILAYER', '.exr'),
        ('TIFF', '.tif'),
        ('BMP', '.bmp'),
        ('HDR', '.hdr'),
        ('TARGA', '.tga'),
    ])
    def test_all_formats(self, format_str, expected_ext):
        settings = {'render.image_settings.file_format': format_str}
        fmt, ext = get_format_and_extension(settings)
        assert fmt == format_str
        assert ext == expected_ext

    def test_empty_string_defaults_to_png(self):
        settings = {'render.image_settings.file_format': ''}
        fmt, ext = get_format_and_extension(settings)
        assert fmt == 'PNG'
        assert ext == '.png'
