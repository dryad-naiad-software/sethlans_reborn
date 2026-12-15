# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Blender benchmark of a worker's devices (BM-1 to BM-11, BM-19).

Each device a worker renders Blender jobs on (``cpu`` and every card in use) renders the packaged BMW27
scene once, and the time of the second frame goes to the manager (``runner``, ``report``). A device takes
no Blender job until that has passed (``capacity.bench_gate``).

* ``due``: the worker's live devices, the settings signature, and what is due or parked.
* ``pump``: the step of the main loop: start the next due benchmark and say whether claims wait.
* ``runner``: one run: the Blender command, its time, its stop.
* ``report``: the report body and what the answer means for the device.
* ``heartbeat``: ``benchmark_settings_sig`` out, the stored rows and the epoch in.

This module holds the constants every part shares, so none of them imports another to read one.
"""
# The packaged scene is ``config.BENCHMARK_BLEND_FILE_PATH`` (Blender Benchmark 2.0, bmw27/main.blend; CC BY 4.0,
# see bmw27.blend.license); this is the SHA-256 it must have.
BLEND_SHA256 = '4f0a12eee016342507a672b66c3c0d317925ecef493d42250191c16864878ea9'

# BM-6: a card renders GPU_SAMPLES; the CPU renders CPU_SAMPLES and its second-frame time is multiplied by
# CPU_SAMPLE_SCALE before it is reported, so every figure is the time of GPU_SAMPLES samples.
GPU_SAMPLES = 4096
CPU_SAMPLES = 512
CPU_SAMPLE_SCALE = GPU_SAMPLES // CPU_SAMPLES

BENCHMARK_TIMEOUT_SECONDS = 600  # the backstop of BM-8
CPU_KEY = 'cpu'
