# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared helpers of the benchmark tests (not a test module): a profile with live identities, and rows."""
from sethlans_worker_agent.benchmark import devices as live_module
from tests.unit.worker.executors._fakes import key, profile

KIND = '10de:2704:00a1'
CPU_NAME = 'Test CPU 9000'


def live(monkeypatch, gpu_slot_count=2, gpu_mode='split', kinds=None, cpu_name=CPU_NAME, **kwargs):
    """A profile and the live devices of it, with card kinds and CPU name faked."""
    prof = profile(gpu_slot_count=gpu_slot_count, gpu_mode=gpu_mode, **kwargs)
    monkeypatch.setattr(live_module, '_card_kinds', lambda: kinds if kinds is not None else {c.key: KIND for c in prof.cards})
    monkeypatch.setattr('sethlans_worker_agent.cpu_detection.get_cpu_name', lambda: cpu_name)
    return prof, live_module.live_devices(prof)


def row_of(device, status='done'):
    return {'device_key': device['device_key'], 'identity': device['identity'],
            'settings_sig': device['settings_sig'], 'status': status}


def card_device(index, sig='a' * 64, identity=KIND):
    return {'device_key': key(index), 'identity': identity, 'settings_sig': sig}
