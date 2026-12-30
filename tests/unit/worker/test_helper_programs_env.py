# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker's helper programs get an environment without the libraries of its own bundle (#832)."""
import os
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from sethlans_worker_agent import cpu_detection
from sethlans_worker_agent.cards import os_probe_macos
from sethlans_worker_agent.gpu_memory import nvidia_smi
from sethlans_worker_agent.idle_detection import contention, input_monitor
from sethlans_worker_agent.utils import file_operations
from tests.unit._packed_program import packed_linux  # noqa: F401 - fixture


def _amd_machine(argv, env=None, **_kwargs):
    """No ``nvidia-smi``; ``rocm-smi`` shows a busy card, but cannot start with a bundle's libraries."""
    if argv[0] != 'rocm-smi':
        raise FileNotFoundError(argv[0])
    folders = (os.environ if env is None else env).get('LD_LIBRARY_PATH', '').split(os.pathsep)
    broken = any(Path(folder).name == '_internal' for folder in folders)
    return subprocess.CompletedProcess(argv, 1 if broken else 0, stdout='GPU[0] : GPU use (%): 95\n', stderr='')


def test_a_busy_amd_card_is_seen_by_the_packed_worker(packed_linux, monkeypatch):  # noqa: F811
    """#832: ``rocm-smi`` did not start, so a card somebody was using counted as free."""
    monkeypatch.setattr(contention.sys, 'platform', 'linux')
    monkeypatch.setattr(subprocess, 'run', _amd_machine)
    assert contention.check_gpu_contention() is True


def _mount_image(tmp_path):
    """Attach, then detach: the mount point counts as there, but cannot be listed."""
    with pytest.MonkeyPatch.context() as patch, pytest.raises(OSError):
        patch.setattr(file_operations.os.path, 'exists', lambda _path: True)
        file_operations.handle_dmg_extraction_on_mac(str(tmp_path / 'a.dmg'), str(tmp_path))


@pytest.mark.parametrize('start', [
    lambda _tmp: contention._check_nvidia_gpu_contention(20),
    lambda _tmp: contention.nvidia_compute_pids(),
    lambda _tmp: input_monitor._get_idle_seconds_linux_dbus(),
    lambda _tmp: nvidia_smi.run_nvidia_smi(['nvidia-smi']),
    lambda _tmp: cpu_detection._get_cpu_name_macos(),
    lambda _tmp: os_probe_macos._run(),
    _mount_image,
], ids=['nvidia-smi load', 'nvidia-smi programs', 'busctl', 'nvidia-smi memory', 'sysctl', 'system_profiler', 'hdiutil'])
def test_each_helper_program_gets_a_clean_environment(packed_linux, monkeypatch, tmp_path, start):  # noqa: F811
    """#832: the user's library path, none of ours."""
    started = MagicMock(return_value=MagicMock(returncode=1, output=b''))
    monkeypatch.setattr(contention.sys, 'platform', 'linux')
    monkeypatch.setattr(subprocess, 'run', started)
    monkeypatch.setattr(nvidia_smi.helper_process, 'run', started)
    start(tmp_path)
    paths = [call.kwargs['env']['LD_LIBRARY_PATH'] for call in started.call_args_list]
    assert paths == [packed_linux.user] * (2 if start is _mount_image else 1)
