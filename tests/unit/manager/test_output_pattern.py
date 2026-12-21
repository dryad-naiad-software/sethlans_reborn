# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The pattern table of ``validate_output_pattern_location`` (UR-SC-1)."""
import pytest
from rest_framework import serializers

from workers.serializers.output_pattern import validate_output_pattern_location

REFUSED = [
    'C:/renders/out_####.png', 'C:\\renders\\out_####.png', '//sub\\out_####.png', '//a/../out_####.png',
    '../out_####.png', '//out:1_####.png', '\\\\host\\share\\out_####.png', '//a/b..c_####.png',
    '/abs/out_####.png', '/out_####.png', '///out_####.png',
]
ALLOWED = ['//render/out_####.png', 'render/out_####.png', '//a/b.c/out_####.png', 'out_####.png', '//out_####.png']


@pytest.mark.parametrize('pattern', REFUSED)
def test_a_refused_pattern(pattern):
    """UR-SC-1: a drive, ``:``, backslash, ``..`` or an absolute start is refused under ``output_file_pattern``."""
    with pytest.raises(serializers.ValidationError) as caught:
        validate_output_pattern_location({'output_file_pattern': pattern})
    assert list(caught.value.detail) == ['output_file_pattern']


@pytest.mark.parametrize('pattern', ALLOWED)
def test_an_allowed_pattern(pattern):
    """UR-SC-1: a leading ``//`` (Blender's relative start) and plain relative folders pass."""
    validate_output_pattern_location({'output_file_pattern': pattern})


def test_a_missing_pattern_passes():
    """UR-SC-1: an update that does not carry the pattern is not checked."""
    validate_output_pattern_location({})
