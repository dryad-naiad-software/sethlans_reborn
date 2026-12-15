# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
The Apple GPU has a benchmark identity on real hardware (BM-2).

The card has no PCI ids, so its identity is ``apple:<card name>``. Without
it the Mac GPU could never pass the benchmark gate. The worker's own
``benchmark.due.live_devices()`` runs in a child with the worker's
environment (as the seeding does), once the worker has its Blender: Blender
is what lists the Metal device. No render.
"""

import os
import platform
import sys

import pytest

from tests.e2e import benchmark_seed
from tests.e2e.core_workflows_harness import CoreWorkflowsHarness

pytestmark = [
    pytest.mark.skipif(
        sys.platform != "darwin" or platform.machine() != "arm64",
        reason="the Apple GPU identity needs Apple Silicon (a Metal device listed by Blender)",
    ),
    pytest.mark.skipif(
        os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted",
        reason="a GitHub-hosted macOS VM has no real Apple GPU for Cycles (Blender lists no Metal device)",
    ),
]


class TestAppleGpuIdentity(CoreWorkflowsHarness):
    """Manager and worker; the worker's Blender is installed before the check (the seed waits for it)."""

    def test_apple_gpu_has_an_apple_identity(self):
        """BM-2: the ``apple-gpu`` device's identity is ``apple:`` followed by the card's name."""
        devices = benchmark_seed.live_devices(self.worker_env)
        by_key = {device["device_key"]: device for device in devices}
        assert "apple-gpu" in by_key, (
            f"Blender listed no single Metal device for the worker (live devices: {sorted(by_key)}); "
            f"the worker is installed with Blender, so the card inventory should hold the Apple GPU")
        identity = by_key["apple-gpu"]["identity"]
        assert identity.startswith("apple:"), f"identity {identity!r} does not start with 'apple:'"
        assert identity[len("apple:"):].strip(), f"identity {identity!r} has no card name after 'apple:'"
