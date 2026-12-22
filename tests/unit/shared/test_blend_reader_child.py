# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The child's side of the scene read: one JSON request in, one JSON reply
out (Blender scenes SC-RD-2, SC-RD-10).
"""
import io
import json
import sys
from types import SimpleNamespace

import pytest

from shared.blend_reader import REPLY_KEYS, child
from tests._zstd_support import needs_zstd
from tests.unit.shared._blend_builder import SCENES


def _run(request) -> tuple:
    raw = request if isinstance(request, bytes) else json.dumps(request).encode()
    out = io.StringIO()
    code = child.run(io.BytesIO(raw), out)
    return code, json.loads(out.getvalue())


@needs_zstd
def test_a_read_prints_exactly_the_reply_keys():
    """SC-RD-10: a successful read prints one object with exactly the SC-RD-6/7/8 keys."""
    code, reply = _run({'path': str(SCENES / 's50z.zip'), 'kind': 'zip', 'blend_path': 's50.blend',
                        'project_version': '5.0'})
    assert code == child.EXIT_OK
    assert tuple(reply) == REPLY_KEYS
    assert (reply['scene_name'], reply['external_files'], reply['warnings']) == ('Scene', 4, [])
    assert reply['outside_files'] == []  # UR-SC-3: all four files are inside the zip


@pytest.mark.parametrize('request_body', [
    b'not json',
    b'[1]',
    {'path': 'x', 'kind': 'blend'},
    {'path': 'x', 'kind': 'tar', 'blend_path': 'x'},
    {'path': 'x', 'kind': 'blend', 'blend_path': 'x', 'extra': 1},
], ids=['not json', 'not an object', 'missing key', 'unknown kind', 'unknown key'])
def test_a_bad_request_is_an_error_reply(request_body):
    """SC-RD-10: a bad request gives exit 2 and only an error."""
    code, reply = _run(request_body)
    assert code == child.EXIT_FAILED
    assert list(reply) == ['error']


def test_an_unreadable_blend_is_an_error_reply(tmp_path):
    """SC-RD-4, SC-RD-10: a reader error is printed as the reply's error, exit 2."""
    path = tmp_path / 'scene.blend'
    path.write_bytes(b'BLENDER-V405' + bytes(40))
    code, reply = _run({'path': str(path), 'kind': 'blend', 'blend_path': 'scene.blend'})
    assert (code, reply) == (child.EXIT_FAILED, {'error': 'unsupported .blend (big-endian)'})


def test_an_os_error_reports_no_local_path(tmp_path):
    """Security review: an OSError's text holds the manager's path; the reply gives the reason only."""
    path = tmp_path / 'secret-folder' / 'scene.blend'
    code, reply = _run({'path': str(path), 'kind': 'blend', 'blend_path': 'scene.blend'})
    assert code == child.EXIT_FAILED
    assert 'secret-folder' not in reply['error'] and reply['error']


def test_memory_error_exits_3_and_prints_nothing(monkeypatch):
    """SC-RD-2: the child's MemoryError leaves at once with exit code 3, writing nothing more."""
    def out_of_memory(*_args, **_kwargs):
        raise MemoryError()

    out, exits = io.StringIO(), []
    request = json.dumps({'path': 'x', 'kind': 'blend', 'blend_path': 'x'}).encode()
    monkeypatch.setattr(child, 'read_scene', out_of_memory)
    monkeypatch.setattr(child, 'apply_limits', lambda: None)  # never on the test process itself
    monkeypatch.setattr(child, 'job_limit_reason', lambda: None)
    monkeypatch.setattr(sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(request)))
    monkeypatch.setattr(sys, 'stdout', out)
    child.main(exit_now=exits.append)
    assert (exits, out.getvalue()) == ([child.EXIT_OUT_OF_MEMORY], '')


@pytest.mark.parametrize('error', [ValueError, RecursionError])
def test_ur_ow_7_a_stray_error_gives_a_fixed_sentence(monkeypatch, error):
    """UR-OW-7: a text the reader did not write (it may hold a manager path) never reaches the reply."""
    def fail(*_args, **_kwargs):
        raise error(r"C:\Users\made.up.user\scenes\a.blend")

    monkeypatch.setattr(child, 'read_scene', fail)
    code, reply = _run({'path': 'x', 'kind': 'blend', 'blend_path': 'x'})
    assert (code, reply) == (child.EXIT_FAILED, {'error': f'unexpected reader error ({error.__name__})'})
