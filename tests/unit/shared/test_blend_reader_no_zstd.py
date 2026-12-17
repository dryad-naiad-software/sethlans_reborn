# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene reader on a Python without zstd (#432; Blender scenes SC-RD-3,
SC-RD-4).

``compression.zstd`` is imported only when a zstd file is opened. A
fresh ``python -I`` with ``_zstd`` blocked in ``sys.modules`` (what a
CPython built without libzstd lacks) imports the reader, reads the plain
and gzip fixtures, and answers a zstd fixture with the reader's normal
error reply. With zstd present, a damaged zstd stream is still a
``damaged`` read error.
"""
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from shared.blend_reader import BlendReadError
from shared.blend_reader.source import NO_ZSTD_MESSAGE, ZSTD_MAGIC, open_source
from tests._zstd_support import needs_zstd
from tests.unit.shared._blend_builder import SCENES

REPO_ROOT = Path(__file__).resolve().parents[3]
BENCHMARK_SCENE = REPO_ROOT / 'worker' / 'sethlans_worker_agent' / 'benchmark' / 'bmw27.blend'

NO_ZSTD_SCRIPT = f"""
import io, json, sys
sys.path.insert(0, {str(REPO_ROOT)!r})
sys.modules['_zstd'] = None  # import of _zstd now fails, as on a Python built without it
from shared.blend_reader import child, read_blend_file
plain = read_blend_file({str(SCENES / 's45.blend')!r}).values
gzip = read_blend_file({str(BENCHMARK_SCENE)!r}).values
out = io.StringIO()
code = child.run(io.BytesIO(json.dumps({{'path': {str(SCENES / 's50.blend')!r}, 'kind': 'blend',
                                        'blend_path': 's50.blend'}}).encode()), out)
print(json.dumps({{'plain': plain, 'gzip': gzip, 'code': code, 'reply': json.loads(out.getvalue()),
                  'exit_failed': child.EXIT_FAILED}}))
"""


@pytest.fixture(scope='module')
def no_zstd_run() -> dict:
    """One isolated interpreter run of ``NO_ZSTD_SCRIPT``; its JSON result."""
    proc = subprocess.run([sys.executable, '-I', '-c', NO_ZSTD_SCRIPT], capture_output=True, timeout=60)
    assert proc.returncode == 0, proc.stderr.decode(errors='replace')[-2000:]
    return json.loads(proc.stdout)


def _expected(json_name: str, blend_name: str) -> dict:
    return json.loads((SCENES / json_name).read_text(encoding='utf-8'))[blend_name]


def test_without_zstd_the_reader_imports_and_reads_plain_and_gzip(no_zstd_run):
    """#432: no ``_zstd``: the package imports and plain and gzip files read as usual."""
    assert no_zstd_run['plain'] == _expected('s45.json', 's45.blend')
    assert no_zstd_run['gzip'] == _expected('bmw27.json', 'bmw27.blend')


def test_without_zstd_a_zstd_blend_is_a_clear_path_free_read_failure(no_zstd_run):
    """#432: no ``_zstd``: a zstd file gets the reader's error reply naming the missing support, no path."""
    assert no_zstd_run['code'] == no_zstd_run['exit_failed']
    assert no_zstd_run['reply'] == {'error': NO_ZSTD_MESSAGE}
    assert 's50' not in no_zstd_run['reply']['error'] and 'scenes' not in no_zstd_run['reply']['error']


@needs_zstd
def test_a_damaged_zstd_stream_is_still_a_damaged_read():
    """#432: with zstd present, ``ZstdError`` from the lazily imported module is still caught as ``damaged``."""
    with pytest.raises(BlendReadError, match=r'^damaged \.blend data \(ZstdError\)$'):
        open_source(io.BytesIO(ZSTD_MAGIC + b'\xff' * 40), cap=1024 * 1024).read(12)
