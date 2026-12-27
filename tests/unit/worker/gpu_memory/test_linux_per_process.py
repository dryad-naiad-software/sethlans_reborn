# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ``linux-drm`` readings per process, and ``process_use.of_pids`` on them (UL-MEM-1, UL-MEM-2; #752)."""
import pytest

from sethlans_worker_agent.gpu_memory import nvidia_smi, process_use
from sethlans_worker_agent.gpu_memory.types import Asked, GpuMemoryReading
from tests.unit.worker.gpu_memory import _nvidia_fixtures as smi
from tests.unit.worker.gpu_memory._fdinfo_fixtures import CARD_A, CARD_B, KEY_A, KEY_B, amdgpu, make_proc
from tests.unit.worker.gpu_memory._linux_fakes import AMD, NVIDIA, PIDS_FLAG, QUERY_GPU_FLAG, amd_files, make_host

ROWS = "0, 00000000:01:00.0, 16303, 1500, Test Card A\n1, 00000000:02:00.0, 16303, 200, Test Card B\n"


@pytest.fixture
def host(mocker, monkeypatch):
    return make_host(mocker, monkeypatch)


def sample(host, pids):
    backend = host.backend()
    assert backend.open() is True
    return backend.sample(frozenset(pids))


def amd_host(host, tmp_path, processes):
    host.card(CARD_A, AMD, files=amd_files(24560, 3000))
    host.card(CARD_B, AMD, files=amd_files(24560, 10))
    host.proc_root = make_proc(tmp_path / 'proc', processes)
    return host


def nvidia_host(host, listing=smi.BUSY):
    host.card('0000:01:00.0', NVIDIA)
    host.card('0000:02:00.0', NVIDIA)
    host.outputs = {QUERY_GPU_FLAG: ROWS, PIDS_FLAG: listing}
    return host


class TestAmd:

    def test_on_the_card_and_outside_it(self, host, tmp_path):
        reading = sample(amd_host(host, tmp_path, {4100: [amdgpu(vram='2000 MiB', gtt='300 MiB')]}), {4100})
        assert reading.per_pid == {KEY_A: {4100: 2000}, KEY_B: {}}
        assert reading.per_pid_shared == {KEY_A: {4100: 300}, KEY_B: {}}
        assert [(gpu.sethlans_used_mb, gpu.other_used_mb) for gpu in reading.gpus] == [(2000, 1000), (0, 10)]
        assert (reading.measures_process, reading.measures_shared) == (True, True)
        assert host.calls == []  # no program is started for AMD cards

    def test_an_unknown_overflow_is_not_measured(self, host, tmp_path):
        """UL-MEM-2: the card figure stands, the overflow is unknown."""
        reading = sample(amd_host(host, tmp_path, {4100: [amdgpu(gtt=None)]}), {4100})
        assert (reading.measures_process, reading.measures_shared) == (True, False)
        assert process_use.of_pids(reading, frozenset({4100})).overflow_mb == {KEY_A: None, KEY_B: 0}


class TestNvidia:

    def test_on_the_card_with_an_unknown_overflow(self, host):
        """UL-MEM-1, UL-MEM-2: no source gives the overflow, so it is never 0."""
        reading = sample(nvidia_host(host), {4100, 4300})
        assert reading.per_pid == {smi.KEY_A: {4100: 600}, smi.KEY_B: {4300: 50}}
        assert reading.per_pid_shared is None and reading.measures_shared is False
        use = process_use.of_pids(reading, frozenset({4100}))
        assert use == ({smi.KEY_A: 600, smi.KEY_B: 0}, {smi.KEY_A: None, smi.KEY_B: None}, frozenset())

    @pytest.mark.parametrize('listing', [None, 'garbage'])
    def test_a_failed_listing_is_unknown_on_every_card(self, host, listing):
        reading = sample(nvidia_host(host, listing), {4100})
        assert reading.per_pid is None and reading.measures_process is False
        assert process_use.of_pids(reading, frozenset({4100})).vram_mb == {smi.KEY_A: None, smi.KEY_B: None}


def test_an_amd_graphics_unit_beside_an_nvidia_card(host, tmp_path):
    """UL-MEM-1: one map for both makes; the overflow only where it is measured."""
    host.card(CARD_A, AMD, files=amd_files())
    host.card('0000:01:00.0', NVIDIA)
    host.outputs = {QUERY_GPU_FLAG: ROWS, PIDS_FLAG: smi.BUSY}
    host.proc_root = make_proc(tmp_path / 'proc', {4100: [amdgpu(vram='8 MiB', gtt='2 MiB')]})
    use = process_use.of_pids(sample(host, {4100}), frozenset({4100}))
    assert use.vram_mb == {KEY_A: 8, smi.KEY_A: 600}
    assert use.overflow_mb == {KEY_A: 2, smi.KEY_A: None}


class TestOfPids:

    READING = GpuMemoryReading(1.0, 'fake', (), per_pid={KEY_A: {1: 100, 2: 20}},
                               asked=Asked((KEY_A, KEY_B), frozenset({1, 2})))

    def test_only_the_given_pids_and_every_card_that_was_asked(self):
        """UL-MEM-1: an unread card stays visible as unknown, also when it was cut from the cards."""
        assert process_use.of_pids(self.READING, frozenset({1})).vram_mb == {KEY_A: 100, KEY_B: None}

    def test_a_pid_the_sample_was_not_given_is_named(self):
        assert process_use.of_pids(self.READING, frozenset({2, 3})).not_asked == {3}

    def test_nothing_from_a_reading_that_did_not_ask(self):
        assert process_use.of_pids(None, frozenset({1})) is None
        assert process_use.of_pids(GpuMemoryReading(1.0, 'fake', ()), frozenset({1})) is None


@pytest.mark.parametrize('windows, asked', [(False, Asked((smi.KEY_A, smi.KEY_B), frozenset({4100}))), (True, None)])
def test_nvidia_smi_alone_says_whether_it_asked(monkeypatch, windows, asked):
    """UL-MEM-1: the fall-back source on Linux answers too; on Windows it never asks."""
    monkeypatch.setattr(nvidia_smi, '_is_windows', lambda: windows)
    outputs = {QUERY_GPU_FLAG: ROWS, PIDS_FLAG: smi.BUSY}
    reading = nvidia_smi.NvidiaSmiBackend(run=lambda args: outputs[args[1]], clock=lambda: 1.0).sample(frozenset({4100}))
    assert reading.asked == asked
