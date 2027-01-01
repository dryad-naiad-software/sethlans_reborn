# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for output format constants in manager/workers/constants.py.

Verifies the FORMAT_EXTENSIONS, PILLOW_COMPATIBLE_FORMATS and
PILLOW_FORMAT_NAMES tables and the RenderSettings image keys. The format
names themselves are pinned with the color depth table
(``test_color_depth_validation.py``).
"""

from workers.constants import (
    FORMAT_EXTENSIONS,
    PILLOW_COMPATIBLE_FORMATS,
    PILLOW_FORMAT_NAMES,
    RenderSettings,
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


def test_pillow_compatible_formats():
    assert isinstance(PILLOW_COMPATIBLE_FORMATS, frozenset)
    assert PILLOW_COMPATIBLE_FORMATS == {'PNG', 'JPEG', 'TIFF', 'BMP', 'TARGA'}


def test_pillow_format_names():
    assert PILLOW_FORMAT_NAMES == {'PNG': 'PNG', 'JPEG': 'JPEG', 'TIFF': 'TIFF', 'BMP': 'BMP', 'TARGA': 'TGA'}


# ---- RenderSettings image keys ----

class TestRenderSettingsImageKeys:
    def test_image_file_format(self):
        assert RenderSettings.IMAGE_FILE_FORMAT == "render.image_settings.file_format"

    def test_image_quality(self):
        assert RenderSettings.IMAGE_QUALITY == "render.image_settings.quality"

    def test_image_color_depth(self):
        assert RenderSettings.IMAGE_COLOR_DEPTH == "render.image_settings.color_depth"

    def test_image_keys_are_dot_separated(self):
        assert '.' in RenderSettings.IMAGE_FILE_FORMAT
        assert '.' in RenderSettings.IMAGE_QUALITY
        assert '.' in RenderSettings.IMAGE_COLOR_DEPTH
