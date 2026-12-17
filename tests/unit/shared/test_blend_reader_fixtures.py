# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene reader on the scene fixtures under ``tests/assets`` (plain, zstd and zip, among
them ``test_scene.blend`` and the sequencer fixtures ``s45v.blend`` and
``s50v.zip``) and the shipped benchmark scene ``bmw27.blend`` (2.77, gzip)
(Blender scenes SC-RD-3 to SC-RD-6, test 1).

Every SC-RD-6 key equals the fixture's JSON, and no field the reader
reads lies past its kept prefix.
"""
import json

import pytest

from shared.blend_reader import read_blend_file, read_zip_entry
from tests._zstd_support import needs_zstd
from tests.unit.shared._blend_builder import ASSETS, SCENES

BENCHMARK_SCENE = ASSETS.parents[1] / 'worker' / 'sethlans_worker_agent' / 'benchmark' / 'bmw27.blend'

CASES = [
    ('scenes/s45.blend', None, 's45.json'),
    ('scenes/s45p.blend', None, 's45p.json'),
    pytest.param('scenes/s50.blend', None, 's50.json', marks=needs_zstd),
    ('scenes/s50c.blend', None, 's50c.json'),
    ('test_scene.blend', None, 'test_scene.json'),
    pytest.param(BENCHMARK_SCENE, None, 'bmw27.json', id='bmw27.blend'),  # cycles_samples 1225: 35 squared (AC-12)
    ('scenes/s45v.blend', None, 's45v.json'),
    pytest.param('scenes/s50v.zip', 's50v.blend', 's50v.json', marks=needs_zstd),
    pytest.param('scenes/s50z.zip', 's50.blend', 's50z.json', marks=needs_zstd),
    ('scenes/s50z.zip', 'other.blend', 's50z.json'),
    ('scenes/s50z.zip', 'lib/props.blend', 's50z.json'),
]


@pytest.mark.parametrize('asset, entry, expected_json', CASES)
def test_reader_values_equal_the_probe_json(asset, entry, expected_json):
    """SC-RD-3..6, test 1: plain, gzip and zstd input, both headers, every SC-RD-6 value."""
    expected = json.loads((SCENES / expected_json).read_text(encoding='utf-8'))
    path = ASSETS / asset
    if entry is None:
        scene = read_blend_file(path)
        want = expected[path.name]
    else:
        scene = read_zip_entry(path, entry)
        want = expected[entry]
    assert scene.values == want
    assert scene.misses == []
