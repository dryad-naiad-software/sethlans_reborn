# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The real card map child, on whatever Vulkan this machine has (UL-CARD-2, UL-CARD-3)."""
import os
import subprocess
import sys
from pathlib import Path

from sethlans_worker_agent.cards import vulkan_map

WORKER_DIR = Path(vulkan_map.__file__).resolve().parents[2]


def _environment():
    return {name: os.environ[name] for name in ('SYSTEMROOT', 'PATH', 'HOME', 'LD_LIBRARY_PATH') if name in os.environ}


def test_the_child_lists_the_devices_or_says_plainly_why_not():
    """UL-CARD-2, UL-CARD-3: no Vulkan and no driver have their own words; a software device has no address."""
    found = vulkan_map.make(_environment(), os.getcwd())
    assert not found.stuck
    if not found.devices:
        assert found.problem in (vulkan_map.NO_LIBRARY, vulkan_map.NO_DRIVER)
    for device in found.devices:
        assert device.name
        if device.type == 4:  # VK_PHYSICAL_DEVICE_TYPE_CPU
            assert device.key is None


def test_the_reserved_argument_answers_without_starting_the_worker():
    """UL-CARD-2: the packaged worker's child is the same check, with none of the worker's modules loaded."""
    done = subprocess.run([sys.executable, '-X', 'importtime', str(WORKER_DIR / 'run_worker.py'), vulkan_map.MAP_ARG],
                          env=_environment(), stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    assert done.returncode == 0 and vulkan_map.parse(done.stdout).problem != vulkan_map.NOT_READABLE
    loaded = {line.rsplit('|', 1)[-1].strip() for line in done.stderr.decode(errors='replace').splitlines()}
    assert {name for name in loaded if name.startswith(('sethlans_worker_agent', 'shared'))} <= {
        'sethlans_worker_agent', 'sethlans_worker_agent.cards', 'sethlans_worker_agent.cards.vulkan_map_child'}
