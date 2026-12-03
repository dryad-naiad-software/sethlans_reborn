# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene reader's child as a real process (Blender scenes SC-RD-2;
security review M1, M2): ``run_manager.py --read-scene`` reads a fixture
without importing Django on every system; over its memory limit the
child exits 3 (Windows: the Job's ``ProcessMemoryLimit``; Linux:
``RLIMIT_AS``); on Windows it refuses to read outside a limited Job; and
closing the Job kills its member.

``_read`` starts the child the way the manager's runner does: on Windows
the child joins a Job with ``JOB_MEMORY_LIMIT`` before the request is
written. It starts suspended and is resumed after the assign, so a venv's
launcher cannot start the real interpreter before the Job holds it.
"""
import json
import subprocess
import sys
from pathlib import Path

import psutil
import pytest

from shared import win_job
from shared.blend_reader import REPLY_KEYS
from shared.blend_reader.child import ADDRESS_LIMIT, ADDRESS_LIMIT_FAILED, EXIT_FAILED, EXIT_OK, EXIT_OUT_OF_MEMORY
from shared.blend_reader.launch import READ_SCENE_FLAG
from shared.blend_reader.limits import JOB_MEMORY_LIMIT
from tests._zstd_support import needs_zstd

REPO_ROOT = Path(__file__).resolve().parents[3]
RUN_MANAGER = REPO_ROOT / 'manager' / 'run_manager.py'
SCENES = REPO_ROOT / 'tests' / 'assets' / 'scenes'
REQUEST = json.dumps({'path': str(SCENES / 's50z.zip'), 'kind': 'zip', 'blend_path': 's50.blend'}).encode()
GIB = 1024 ** 3
CREATE_SUSPENDED = 0x00000004  # winbase.h; subprocess has no name for it

# Runs run_manager.py as __main__ with --read-scene; after the child's exit, stderr says whether Django loaded.
NO_DJANGO_PROBE = f"""
import runpy, sys
sys.argv = [{str(RUN_MANAGER)!r}, {READ_SCENE_FLAG!r}]
try:
    runpy.run_path(sys.argv[0], run_name='__main__')
finally:
    sys.stderr.write('django=%s' % any(name.split('.')[0] == 'django' for name in sys.modules))
"""

# The real child.main (its own limits and checks) with an allocation over both memory limits as its read.
ALLOCATING_CHILD = f"""
import sys
sys.path.insert(0, {str(REPO_ROOT)!r})
from shared.blend_reader import child
child.read_scene = lambda *args, **kwargs: bytearray({max(ADDRESS_LIMIT, JOB_MEMORY_LIMIT) + GIB})
sys.exit(child.main())
"""


def _job_objects_work() -> bool:
    job = win_job.create_job()
    win_job.close_job(job)
    return job is not None


JOBS = _job_objects_work()
needs_job_objects = pytest.mark.skipif(not JOBS, reason='needs Windows Job Objects')
needs_enforced_limit = pytest.mark.skipif(
    not (JOBS or sys.platform.startswith('linux')),
    reason='the child enforces its memory limit only under a Windows Job or Linux RLIMIT_AS (M2 (a))')


def _read(script: str, cwd: Path, in_job: bool = JOBS) -> tuple[int, bytes, bytes]:
    """``python -c script`` with ``REQUEST`` on stdin; when ``in_job``, inside a limited Job first (the runner's order)."""
    job = win_job.create_job(process_memory_limit=JOB_MEMORY_LIMIT) if in_job else None
    proc = subprocess.Popen([sys.executable, '-c', script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, cwd=str(cwd), creationflags=CREATE_SUSPENDED if in_job else 0)
    try:
        if in_job:
            assert win_job.assign_process(job, proc) is True
            psutil.Process(proc.pid).resume()
        out, err = proc.communicate(REQUEST, timeout=60)
    finally:
        win_job.close_job(job)
        proc.kill()
        proc.wait(timeout=10)
    return proc.returncode, out, err


@needs_zstd
def test_read_scene_flag_reads_a_scene_without_django(tmp_path):
    """SC-RD-2, M2: a real run_manager.py --read-scene read succeeds on this system (macOS with or without
    RLIMIT_AS, Linux under it, Windows inside its Job), before any Django import: one reply, exit 0."""
    code, out, err = _read(NO_DJANGO_PROBE, tmp_path)
    assert err.decode().endswith('django=False'), err.decode()[-500:]
    assert code == EXIT_OK, out[-500:]
    assert tuple(json.loads(out)) == REPLY_KEYS


@needs_enforced_limit
def test_an_allocation_over_the_memory_limit_exits_3(tmp_path):
    """SC-RD-2, M2: over the Job's ProcessMemoryLimit (Windows) or RLIMIT_AS (Linux) the read fails as
    MemoryError: exit 3, nothing on stdout."""
    code, out, _err = _read(ALLOCATING_CHILD, tmp_path)
    assert (code, out) == (EXIT_OUT_OF_MEMORY, b'')


@needs_job_objects
def test_outside_a_limited_job_the_child_reads_nothing(tmp_path):
    """M1: on Windows a child outside a Job with the memory limit refuses: exit 2 with the reason, no read."""
    code, out, _err = _read(ALLOCATING_CHILD, tmp_path, in_job=False)
    assert (code, json.loads(out)) == (EXIT_FAILED, {'error': ADDRESS_LIMIT_FAILED})


@needs_job_objects
def test_closing_the_job_kills_its_member():
    """SC-RD-2: KILL_ON_JOB_CLOSE: close_job ends a child still waiting on stdin."""
    job = win_job.create_job(process_memory_limit=128 * 1024 * 1024)
    proc = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert win_job.assign_process(job, proc.pid) is True
        win_job.close_job(job)
        proc.wait(timeout=10)  # stdin stays open: only the kill can end it (its exit code is 0 here)
    finally:
        proc.kill()
        proc.stdin.close()
        proc.wait(timeout=10)
