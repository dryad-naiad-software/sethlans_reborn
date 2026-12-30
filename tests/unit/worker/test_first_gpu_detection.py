# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which installed Blender the first GPU detection uses, and what it does when one fails (#255).

The newest version is asked first. A failed attempt moves on to the next one,
at most three runs in all; an empty list is an answer, not a failure.
"""
import json
import logging
import threading
from pathlib import Path

import pytest

from sethlans_worker_agent import agent_shutdown, hardware_detection, job_processor
from sethlans_worker_agent.capacity import card_check, drift, rebuild
from sethlans_worker_agent.cards import inventory, screens, startup_log, store
from sethlans_worker_agent.cards import warnings as card_warnings
from sethlans_worker_agent.tool_manager import tool_manager_instance
from sethlans_worker_agent.web_ui import cards_cache, cards_view
from tests.unit.worker._card_check_env import CardEnv
from tests.unit.worker.executors._fakes import fake_cards

RAW = [{'index': 0, 'name': 'AMD Radeon', 'type': 'HIP', 'id': 'HIP_A'}]
FAILED = 'no list'


def _records(caplog):
    """The lines of the detection itself; what Blender wrote is logged beside them (#827, test_blender_output.py)."""
    return [record for record in caplog.records if record.name == hardware_detection.logger.name]


@pytest.fixture
def blenders(mocker, monkeypatch, tmp_path):
    """``blenders(version=stdout, ...)`` installs those versions, scanned in that order; ``.asked`` lists the runs,
    ``.on_run`` is called during each."""
    monkeypatch.setattr(hardware_detection, '_gpu_details_cache', None)
    monkeypatch.setattr(hardware_detection, '_gpu_details_blender_exe', None)
    monkeypatch.setattr(hardware_detection, '_gpu_devices_cache', None)
    outputs, asked = {}, []

    def path_of(version):
        return str(tmp_path / f'blender-{version}-linux-x64' / 'blender')

    def run(command, **_kwargs):
        version = next(v for v in outputs if path_of(v) == command[0])
        asked.append(version)
        install.on_run()
        return mocker.MagicMock(stdout=outputs[version])

    def install(answers):
        for version in answers:
            executable = Path(path_of(version))
            executable.parent.mkdir()
            executable.write_text('')
        outputs.update(answers)

    mocker.patch.object(tool_manager_instance, 'scan_for_local_blenders',
                        side_effect=lambda: [{'version': v, 'platform': 'linux-x64'} for v in outputs])
    mocker.patch.object(tool_manager_instance, 'get_blender_executable_path', side_effect=path_of)
    mocker.patch('sethlans_worker_agent.blender_process.run', side_effect=run)
    install.asked, install.path_of, install.outputs, install.on_run = asked, path_of, outputs, lambda: None
    return install


def test_the_newest_version_is_asked_whatever_the_scan_order(blenders):
    """#255: compared by number, so 5.10 is newer than 5.9."""
    blenders({'4.5.9': json.dumps(RAW), '5.10.0': json.dumps(RAW), '5.9.1': json.dumps(RAW)})

    assert hardware_detection.get_gpu_device_details() == RAW

    assert blenders.asked == ['5.10.0']


@pytest.mark.parametrize('broken', [FAILED, '[{"index": 0, "name": "AMD Radeon", "id": "HIP_A"}]'],
                         ids=['no-list', 'malformed-record'])
def test_a_broken_newest_version_gives_way_to_the_next(blenders, caplog, broken):
    """#255: an install that failed part-way keeps its executable; the version that worked is remembered."""
    blenders({'4.5.9': json.dumps(RAW), '5.1.0': broken})

    with caplog.at_level(logging.WARNING, logger=hardware_detection.logger.name):
        assert hardware_detection.get_gpu_device_details() == RAW

    assert blenders.asked == ['5.1.0', '4.5.9']
    assert hardware_detection._gpu_details_blender_exe == blenders.path_of('4.5.9')
    [record] = _records(caplog)
    assert record.levelno == logging.WARNING and 'Blender 5.1.0 failed' in record.getMessage()


@pytest.mark.parametrize('installed, asked', [
    (['5.1.0'], ['5.1.0', '5.1.0']),
    (['4.5.9', '5.1.0'], ['5.1.0', '4.5.9', '5.1.0']),
    (['4.2.3', '4.5.9', '5.0.1', '5.1.0'], ['5.1.0', '5.0.1', '4.5.9']),
], ids=['one-version', 'two-versions', 'four-versions'])
def test_attempts_when_all_fail(blenders, caplog, installed, asked):
    """#255: at most three runs, the newest twice with fewer versions; "no GPUs" is cached only then."""
    blenders(dict.fromkeys(installed, FAILED))

    with caplog.at_level(logging.WARNING, logger=hardware_detection.logger.name):
        assert hardware_detection.get_gpu_device_details() == []

    assert blenders.asked == asked
    assert [r.levelno for r in _records(caplog)] == [logging.WARNING] * len(asked) + [logging.ERROR]
    assert hardware_detection._gpu_details_cache == [] and hardware_detection._gpu_details_blender_exe is None


def test_an_empty_list_is_an_answer(blenders):
    """#255: a machine without GPUs is not asked again, neither with another version nor by a later call."""
    blenders({'4.5.9': json.dumps(RAW), '5.1.0': '[]'})

    assert hardware_detection.get_gpu_device_details() == []
    assert hardware_detection.detect_gpu_devices() == []

    assert blenders.asked == ['5.1.0']
    assert hardware_detection._gpu_details_blender_exe == blenders.path_of('5.1.0')


def test_a_bracketed_log_line_before_the_list_is_skipped(blenders):
    """#255: the first detection and the periodic check read the output the same way."""
    blenders({'5.1.0': f'[an add-on message]\n{json.dumps(RAW)}\n'})

    assert hardware_detection.get_gpu_device_details() == RAW


def test_no_further_attempt_once_the_worker_is_stopping(blenders, monkeypatch, caplog):
    """#255: a quit during a failing attempt does not wait for two more runs, and is not reported as a failure."""
    stopping = threading.Event()
    monkeypatch.setattr(agent_shutdown, '_shutdown_event', stopping)
    blenders({'4.5.9': json.dumps(RAW), '5.1.0': FAILED})
    blenders.on_run = stopping.set

    with caplog.at_level(logging.WARNING, logger=hardware_detection.logger.name):
        assert hardware_detection.get_gpu_device_details() == []

    assert blenders.asked == ['5.1.0']
    assert [r.levelno for r in _records(caplog)] == [logging.WARNING]


@pytest.fixture
def machine(blenders, monkeypatch, mocker):
    """One ticked card, with the real Blender list and the real periodic detection."""
    cached_blender_list = startup_log.cached_blender_list
    fake = CardEnv(monkeypatch, count=1, method='gpu')
    monkeypatch.setattr(startup_log, 'cached_blender_list', cached_blender_list)
    monkeypatch.setattr(card_check, 'detect_physical_gpus_now', drift.detect_physical_gpus_now)
    monkeypatch.setattr(screens, 'marked', lambda inv: inv)  # not this machine's screens
    mocker.patch.object(job_processor.system_monitor, 'get_cpu_thread_count', return_value=8)
    return fake


def _shown():
    """The card page's answer, through the probe cache."""
    return cards_view.view(cards_cache.cached_probe(), store.snapshot())


def test_a_ticked_card_comes_back_after_a_failed_start(blenders, machine):
    """#255: what the log says after a start whose detections all failed: the periodic check brings the card
    back without a restart, while the reported GPU list stays empty until one."""
    blenders({'5.1.0': FAILED})
    cap = job_processor.init_capacity()
    assert cap.profile.cards == () and startup_log.cached_blender_list()[0] is inventory.BLENDER_CHECK_FAILED

    blenders.outputs['5.1.0'] = json.dumps(machine.blender_records())
    assert cap.assert_gpu_list_unchanged() is None

    assert rebuild.step(cap) == rebuild.SWAPPED and cap.profile.cards == fake_cards(1)
    assert hardware_detection.get_gpu_device_details() == []


def test_a_card_found_after_a_failed_start_is_shown_as_offered(blenders, machine):
    """#723: the page said "not offered by Blender 5.1.0" about the card the worker renders on."""
    blenders({'5.1.0': FAILED})
    cap = job_processor.init_capacity()
    before = _shown()
    assert before['blender_check'] == 'failed' and before['cards'][0]['note'] == inventory.NOTE_BLENDER_FAILED

    blenders.outputs['5.1.0'] = json.dumps(machine.blender_records())
    cap.assert_gpu_list_unchanged()

    after = _shown()  # at once: the cached probe was joined with the old list
    [card] = after['cards']
    assert (card['note'], card['backend'], card['state']) == ('', fake_cards(1)[0].backend, 'ok')
    assert (after['blender_check'], after['blender_version'], after['problem']) == ('done', '5.1.0', '')
    card_warnings.forget()
    assert card_warnings.log_engine_warning(7, 'BLENDER_EEVEE') is False  # every card is in use


@pytest.mark.parametrize('os_probe_failed', [False, True])
def test_a_normal_start_shows_the_same_after_a_check(blenders, machine, os_probe_failed):
    """#723: a check that finds the same cards changes nothing on the page (the names of the startup list
    are shown when the operating system cannot list the cards) and keeps the cached probe."""
    blenders({'5.1.0': json.dumps(machine.blender_records())})
    cap = job_processor.init_capacity()
    machine.fail_probe = os_probe_failed
    before = _shown()
    assert before['cards'][0]['name'] == fake_cards(1)[0].name
    machine.fail_probe = False

    cap.assert_gpu_list_unchanged()
    machine.fail_probe = os_probe_failed
    assert _shown() == before

    probe = cards_cache.cached_probe()
    machine.fail_probe = False
    cap.assert_gpu_list_unchanged()
    assert cards_cache.cached_probe() is probe
