# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The GPU memory samples a phase gives the process runner (re-exported by ``process_runner``)."""
import time
from typing import Callable, Optional

from sethlans_worker_agent.unreal_executor.runner_types import VRAM_TICK_SECONDS

UNSEEN_MAX_AGE_S = VRAM_TICK_SECONDS / 2


def phase_vram_sample(sampler, unseen: Optional[Callable[[], bool]] = None) -> Callable:
    """``RunSpec.vram_sample`` for a ``VramSampler``: a reading at most one tick old (FR-WD-10, Dom R3-11).

    The runner calls it every ``VRAM_TICK_SECONDS`` with a relative timeout
    (``VRAM_SAMPLE_TIMEOUT_S``); the deadline is computed here on the
    sampler's own clock (``time.monotonic``), never from the runner's clock
    (Conc L4). Samples are at most 2 s apart and one slow ``nvidia-smi``
    call cannot stretch the interval.

    The sample of the tick before is just under one tick old, so about every
    second call gets it again. While ``unseen`` says that the start was not yet
    seen on its card, every call gets a new one: a very short render can hold its
    memory for less than 2 s (#824).
    """
    def sample(timeout_s: float):
        max_age_s = UNSEEN_MAX_AGE_S if unseen is not None and unseen() else VRAM_TICK_SECONDS
        return sampler.fresh(max_age_s=max_age_s, deadline=time.monotonic() + timeout_s)
    return sample
