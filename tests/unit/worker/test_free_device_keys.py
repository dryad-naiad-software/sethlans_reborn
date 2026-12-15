# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""TL-7 / TL-2: the poll names the free, cleared devices in reservation order (BM-10 gate)."""
import pytest

from sethlans_worker_agent import job_processor, system_monitor
from sethlans_worker_agent.benchmark import due
from sethlans_worker_agent.capacity import WorkerCapacity
from tests.unit.worker.executors._fakes import key, profile


@pytest.fixture(autouse=True)
def open_benchmark_gate():
    """Replace the shared fixture that clears every device: these tests drive the real gate (BM-10)."""


def _cap(cleared='all', **kwargs):
    """A capacity whose gate clears ``cleared`` (a set of device keys, or every device for 'all')."""
    cap = WorkerCapacity(profile(**kwargs))
    if cleared == 'all':
        cleared = {'cpu', *cap.profile.card_keys}
    cap.set_cleared(due.settings_signature(cap.profile), cleared)
    return cap


def test_split_mode_lists_free_cards_in_address_order_then_cpu():
    """TL-7: split mode names each free cleared card in PCI order, then ``cpu``."""
    assert _cap(gpu_slot_count=3).free_device_keys() == [key(0), key(1), key(2), 'cpu']


def test_split_mode_skips_a_held_card():
    """TL-7: a card held by a job is not free, so it is not named."""
    cap = _cap(gpu_slot_count=2)
    assert cap.reserve_for_job(1, 'GPU').card_keys == (key(0),)
    assert cap.free_device_keys() == [key(1), 'cpu']


def test_a_held_cpu_slot_is_not_named():
    """TL-7: the CPU slot in use leaves ``cpu`` out."""
    cap = _cap(gpu_slot_count=1)
    assert cap.reserve_for_job(1, 'CPU').device_used == 'CPU'
    assert cap.free_device_keys() == [key(0)]


def test_combined_mode_names_one_joined_entry_while_the_slot_is_free():
    """TL-7: combined mode is one ``+``-joined entry of every card, then ``cpu``."""
    assert _cap(gpu_slot_count=1, gpu_mode='combined').free_device_keys() == [f'{key(0)}+{key(1)}', 'cpu']


def test_combined_mode_names_no_gpu_entry_once_the_slot_is_held():
    """TL-7: a held combined slot is not free as a whole, so only ``cpu`` remains."""
    cap = _cap(gpu_slot_count=1, gpu_mode='combined')
    assert cap.reserve_for_job(1, 'GPU').card_keys == (key(0), key(1))
    assert cap.free_device_keys() == ['cpu']


def test_nothing_gpu_side_while_a_rebuild_is_pending(mocker):
    """TL-7: no card is named while a slot rebuild is pending; the CPU still is."""
    mocker.patch('sethlans_worker_agent.capacity.rebuild.pending', return_value=True)
    assert _cap(gpu_slot_count=2).free_device_keys() == ['cpu']


def test_only_cleared_devices_are_named():
    """BM-10: an uncleared card and an uncleared cpu are left out."""
    assert _cap(cleared={key(1)}, gpu_slot_count=2).free_device_keys() == [key(1)]
    assert _cap(cleared={'cpu'}, gpu_slot_count=2).free_device_keys() == ['cpu']


def test_nothing_is_named_before_the_gate_is_set():
    """BM-10: no heartbeat answer yet, no device is named."""
    cap = WorkerCapacity(profile(gpu_slot_count=2))
    assert cap.free_device_keys() == []


@pytest.fixture
def poll_env(mocker, monkeypatch):
    mocker.patch.object(system_monitor, 'reported_blender_versions', return_value=frozenset())
    mocker.patch('sethlans_worker_agent.job_processor.tool_manager_instance.scan_for_local_blenders', return_value=[])

    def install(capacity):
        monkeypatch.setattr(job_processor, '_capacity', capacity)
    return install


def test_poll_params_include_free_devices_when_some_are_free(poll_env):
    """TL-7: ``free_devices`` is the comma-joined free device list."""
    poll_env(_cap(gpu_slot_count=1))
    params = job_processor._build_poll_params(['GPU'], {})
    assert params['free_devices'] == f'{key(0)},cpu'


@pytest.mark.parametrize('capacity', [None, WorkerCapacity(profile(gpu_slot_count=1))], ids=['no_capacity', 'none_free'])
def test_poll_params_omit_free_devices_when_the_list_is_empty(poll_env, capacity):
    """TL-7: no capacity, or nothing cleared and free, sends no ``free_devices``."""
    poll_env(capacity)
    assert 'free_devices' not in job_processor._build_poll_params([], {})
