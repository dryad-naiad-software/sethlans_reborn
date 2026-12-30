# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""BM-1, BM-2, BM-3, BM-9: the live devices, the settings signature and which devices are due."""
import dataclasses
import hashlib
import json

import pytest

from sethlans_worker_agent.benchmark import devices as live_module, due
from tests.unit.worker.benchmark._bench import CPU_NAME, KIND, live, row_of
from tests.unit.worker.executors._fakes import key


def _keys(devices):
    return [device['device_key'] for device in devices]


def test_live_devices_are_the_cards_in_address_order_then_cpu(monkeypatch):
    """BM-1, BM-2: each card of the profile by its kind, then ``cpu`` by its name; one signature for all."""
    _, devices = live(monkeypatch)
    assert _keys(devices) == [key(0), key(1), 'cpu']
    assert [device['identity'] for device in devices] == [KIND, KIND, CPU_NAME]
    assert len({device['settings_sig'] for device in devices}) == 1 and len(devices[0]['settings_sig']) == 64


def test_a_cpu_only_profile_without_a_cpu_slot_has_no_cpu_device(monkeypatch):
    """BM-1: ``cpu`` only when the profile has a CPU slot."""
    _, devices = live(monkeypatch, gpu_slot_count=1, cpu_slot_count=0)
    assert _keys(devices) == [key(0)]


def test_a_card_without_a_kind_has_an_empty_identity(monkeypatch):
    """BM-2: no vendor or device id, no identity; the pump parks such a device."""
    _, devices = live(monkeypatch, gpu_slot_count=1, kinds={})
    assert devices[0]['identity'] == ''


def test_a_matching_done_row_is_not_due_and_clears_the_device(monkeypatch):
    """BM-3, BM-10: a row with the same key, identity and signature; another kind is due."""
    _, devices = live(monkeypatch)
    due.record_answer([row_of(devices[0]), row_of(devices[2]), dict(row_of(devices[1]), identity='10de:9999:0000')], 1)
    assert _keys(due.due_devices(devices)) == [key(1)]
    assert due.cleared_keys(devices) == {key(0), 'cpu'}


def test_a_new_signature_makes_every_device_due(monkeypatch):
    """BM-2: a change of method, cards, mode, threads or a backend changes the one signature."""
    prof, devices = live(monkeypatch)
    due.record_answer([row_of(device) for device in devices], 1)
    assert due.due_devices(devices) == []
    for change in ({'cpu_threads_effective': 3}, {'method': 'gpu'}, {'gpu_mode': 'combined'},
                   {'cards': prof.cards[:1]}, {'cards': (prof.cards[0]._replace(backend='OPTIX'), prof.cards[1])}):
        assert due.settings_signature(dataclasses.replace(prof, **change)) != due.settings_signature(prof)


def test_a_result_of_the_old_test_is_due_again(monkeypatch):
    """#843: the signature without the test's size and samples, as sent before they changed, no longer matches."""
    prof, devices = live(monkeypatch)
    body = {'method': prof.method, 'gpu_mode': prof.gpu_mode, 'cpu_threads': prof.cpu_threads_effective,
            'cards': [[card.key, card.backend] for card in prof.cards]}
    old = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode('ascii')).hexdigest()
    due.record_answer([dict(row_of(device), settings_sig=old) for device in devices], 1)
    assert due.due_devices(devices) == devices
    assert due.cleared_keys(devices) == frozenset()


def test_a_failed_row_is_due_once_per_process(monkeypatch):
    """BM-3: a failed device is tried once more after a restart, and not again in the same run."""
    _, devices = live(monkeypatch, gpu_slot_count=1)
    due.record_answer([row_of(device, 'failed') for device in devices], 1)
    assert _keys(due.due_devices(devices)) == [key(0), 'cpu']
    due.mark_started(devices[0])
    assert _keys(due.due_devices(devices)) == ['cpu']
    assert due.cleared_keys(devices) == frozenset()


def test_a_reported_device_waits_until_its_row_is_listed_or_ten_minutes(monkeypatch):
    """BM-9: after a 200 the next passes do not run it again; an answer listing it, or the time, ends the wait."""
    _, devices = live(monkeypatch, gpu_slot_count=1)
    clock = [1000.0]
    monkeypatch.setattr(due, '_clock', lambda: clock[0])
    due.record_answer([], 1)
    due.note_outcome(devices[0], 'reported')
    assert key(0) not in _keys(due.due_devices(devices))
    clock[0] += due.REPORTED_SECONDS
    assert key(0) in _keys(due.due_devices(devices))
    due.note_outcome(devices[0], 'reported')
    due.record_answer([row_of(devices[0])], 1)  # the answer lists it: it leaves the set (and the row stops it)
    assert key(0) not in _keys(due.due_devices(devices)) and not due._reported


def test_a_stale_epoch_makes_the_device_due_again_not_parked(monkeypatch):
    """BM-9: 409 stale_epoch leaves the has-run set; the next answer (new epoch) makes it due, no 4xx park."""
    _, devices = live(monkeypatch, gpu_slot_count=1)
    due.record_answer([row_of(devices[0], 'failed')], 1)
    due.mark_started(devices[0])
    due.note_outcome(devices[0], 'stale')
    assert not due.is_parked_4xx(devices[0])
    assert key(0) in _keys(due.due_devices(devices))


def test_a_refused_report_parks_until_the_signature_changes(monkeypatch):
    """BM-9: another 4xx parks the device (its key, identity and signature) until a restart or a change."""
    prof, devices = live(monkeypatch, gpu_slot_count=1)
    due.note_outcome(devices[0], 'rejected')
    assert due.is_parked_4xx(devices[0])
    assert not due.is_parked_4xx(dict(devices[0], settings_sig='b' * 64))


def test_no_answer_backs_off_ten_minutes(monkeypatch):
    """BM-9: after a final failure of the report the device waits 10 min before it is due again."""
    _, devices = live(monkeypatch, gpu_slot_count=1)
    clock = [50.0]
    monkeypatch.setattr(due, '_clock', lambda: clock[0])
    due.record_answer([], 1)
    due.note_outcome(devices[0], 'unsent')
    assert key(0) not in _keys(due.due_devices(devices))
    clock[0] += due.BACKOFF_SECONDS
    assert key(0) in _keys(due.due_devices(devices))


def test_run_again_resets_what_the_process_remembers(monkeypatch):
    """BM-15: a new epoch (rows deleted) makes every device due, a failed one included."""
    _, devices = live(monkeypatch, gpu_slot_count=1)
    due.record_answer([row_of(devices[0], 'failed')], 1)
    due.mark_started(devices[0])
    due.record_answer([row_of(devices[0], 'failed')], 2)
    assert key(0) in _keys(due.due_devices(devices))


@pytest.mark.parametrize('name', ['Intel(R) Core(TM) i7-9700K CPU @ 3.60GHz', 'AMD Ryzen 7 3700X 8-Core Processor'])
def test_a_cpu_name_the_manager_stores_is_the_identity(monkeypatch, name):
    """BM-2: the identity is the name as the heartbeat reports it; one the manager would blank has none."""
    _, devices = live(monkeypatch, gpu_slot_count=0, cpu_name=name)
    assert devices[-1]['identity'] == name
    live_module.cpu_identity.cache_clear()
    _, devices = live(monkeypatch, gpu_slot_count=0, cpu_name='CPU <script>')
    assert devices[-1]['identity'] == ''


def test_the_apple_gpu_is_identified_by_the_name_the_card_report_sends(monkeypatch, mocker):
    """BM-2: ``apple:<name>`` from the report's cleaned name; the device is due, and the pump does not park it."""
    from types import SimpleNamespace
    from sethlans_worker_agent.benchmark import pump
    from sethlans_worker_agent.cards.in_use import CardInUse
    from sethlans_worker_agent.cards.inventory import Card
    from sethlans_worker_agent.web_ui import cards_cache
    from sethlans_worker_agent.capacity import WorkerCapacity
    prof, _ = live(monkeypatch, gpu_slot_count=1, cpu_slot_count=0)
    prof = dataclasses.replace(prof, cards=(CardInUse('apple-gpu', 'Apple M2', 'METAL_0', 'METAL'),))
    probe = SimpleNamespace(inventory=SimpleNamespace(cards=(Card(key='apple-gpu', name='Apple M2 é'),)))
    monkeypatch.undo()  # the real _card_kinds, with a fake probe
    mocker.patch.object(cards_cache, 'report_probe', return_value=probe)
    devices = live_module.live_devices(prof)
    assert devices[0]['identity'] == 'apple:Apple M2 ?'  # the report's printable-ASCII text
    assert _keys(due.due_devices(devices)) == ['apple-gpu']
    assert pump._park_reason(WorkerCapacity(prof), devices[0], True) is None


def test_a_stale_epoch_waits_for_a_new_epoch_not_the_same_one(monkeypatch):
    """BM-9: the run's epoch is still the current one: another run would be refused again; a new epoch ends the wait."""
    _, devices = live(monkeypatch, gpu_slot_count=1)
    due.record_answer([], 1)
    due.note_outcome(devices[0], 'stale', 1)
    assert key(0) not in _keys(due.due_devices(devices))
    due.record_answer([], 2)
    assert key(0) in _keys(due.due_devices(devices))
    due.note_outcome(devices[0], 'stale', 1)  # a run of the old epoch, the new one already known: due at once
    assert key(0) in _keys(due.due_devices(devices))
