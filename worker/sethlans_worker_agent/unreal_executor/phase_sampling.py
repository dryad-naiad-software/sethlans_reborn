# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The GPU memory samples a phase gives the process runner (re-exported by ``process_runner``)."""
import time
from typing import Callable

from sethlans_worker_agent.unreal_executor.runner_types import VRAM_TICK_SECONDS


def phase_vram_sample(sampler) -> Callable:
    """``RunSpec.vram_sample`` for a ``VramSampler``: a reading at most one tick old (FR-WD-10, Dom R3-11).

    The runner calls it every ``VRAM_TICK_SECONDS`` with a relative timeout
    (``VRAM_SAMPLE_TIMEOUT_S``); the deadline is computed here on the
    sampler's own clock (``time.monotonic``), never from the runner's clock
    (Conc L4). Samples are at most 2 s apart and one slow ``nvidia-smi``
    call cannot stretch the interval.
    """
    return lambda timeout_s: sampler.fresh(max_age_s=VRAM_TICK_SECONDS, deadline=time.monotonic() + timeout_s)
