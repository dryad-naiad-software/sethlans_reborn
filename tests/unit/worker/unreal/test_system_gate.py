# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""May this computer render Unreal at all, and which system's rules apply (#749, UL-ENG-4)."""
import pytest

from sethlans_worker_agent import config_unreal, unreal_bridge
from sethlans_worker_agent.unreal_executor import capabilities, posix_facts, runtime, system_gate, system_table
from tests._unreal_system import LINUX, MACOS, WINDOWS, pin_system
from tests._unreal_worker_state import FakeSampler, enable_unreal, unreal_runtime_reset  # noqa: F401

from ._posix_fakes import ROOT, WORKER, FakeFacts

pytestmark = pytest.mark.usefixtures('unreal_runtime_reset')

VARIABLE = 'SETHLANS_UNREAL_LINUX_TEST'


@pytest.mark.parametrize('platform, value, uid, reason', [
    (WINDOWS, None, None, ''),
    (LINUX, '1', WORKER, ''),
    (LINUX, None, WORKER, 'Unreal rendering is not available on Linux yet'),
    (LINUX, 'yes', WORKER, 'Unreal rendering is not available on Linux yet'),
    (LINUX, '1', ROOT, system_gate.ROOT_REASON),
    (MACOS, '1', WORKER, 'Unreal rendering is not available on macOS yet'),
    ('freebsd14', '1', WORKER, 'Unreal rendering is not available on freebsd14 yet'),
])
def test_who_may_render_unreal(monkeypatch, platform, value, uid, reason):
    """UL-ENG-4: a system without rules, one that is not opened yet, and root are refused in plain words."""
    pin_system(monkeypatch, platform)
    monkeypatch.setattr(posix_facts, 'current', FakeFacts(uid=uid))
    monkeypatch.delenv(VARIABLE, raising=False)
    if value is not None:
        monkeypatch.setenv(VARIABLE, value)
    assert system_gate.closed_reason() == reason


@pytest.mark.parametrize('platform, name', [(LINUX, 'Linux'), (MACOS, 'macOS')])
def test_a_closed_gate_checks_and_looks_for_nothing(monkeypatch, platform, name):
    """UL-ENG-4: the reason is reported; no cache folder, lock, thread or engine search."""
    calls = enable_unreal(monkeypatch)
    pin_system(monkeypatch, platform)
    monkeypatch.delenv(VARIABLE, raising=False)
    snapshot = capabilities.snapshot()
    assert snapshot['disabled_reason'] == f'Unreal rendering is not available on {name} yet'
    assert snapshot['enabled'] is False and set(calls.values()) == {0}
    assert runtime.sampler() is None


def test_a_made_up_memory_size_keeps_unreal_off_on_linux(monkeypatch):
    """UL-CARD-6: it has no figures per process, so no start could be proven; heartbeat and page name the setting."""
    calls = enable_unreal(monkeypatch)
    pin_system(monkeypatch, LINUX)
    monkeypatch.setattr(posix_facts, 'current', FakeFacts(uid=WORKER))
    monkeypatch.setenv(VARIABLE, '1')
    monkeypatch.setattr(config_unreal, 'VRAM_MB', 24000)
    snapshot = capabilities.snapshot()
    reason = snapshot['disabled_reason']
    assert snapshot['enabled'] is False and len(reason) < capabilities.MAX_REASON_LENGTH
    assert reason.startswith('SETHLANS_UNREAL_VRAM_MB cannot be used on Linux') and 'Remove the setting' in reason
    assert unreal_bridge.setting_note() == reason
    assert calls['prepare'] == calls['threads'] == 0 and runtime.sampler() is None     # no map, no card taken out
    assert capabilities.poll_params(can_take=True) == {} and capabilities.gpu_memory_payload() is None
    monkeypatch.setattr(config_unreal, 'ENABLED', False)
    assert unreal_bridge.setting_note() == ''


@pytest.mark.parametrize('platform, size', [(WINDOWS, 24000), (LINUX, 0)])
def test_the_setting_is_refused_nowhere_else(monkeypatch, platform, size):
    """UL-WIN-1: Windows keeps it; without it Linux starts."""
    calls = enable_unreal(monkeypatch)
    pin_system(monkeypatch, platform)
    monkeypatch.setattr(posix_facts, 'current', FakeFacts(uid=WORKER))
    monkeypatch.setenv(VARIABLE, '1')
    monkeypatch.setattr(config_unreal, 'VRAM_MB', size)
    assert capabilities.snapshot()['enabled'] is True and calls['threads'] == 1
    assert unreal_bridge.setting_note() == ''


def test_linux_without_a_reading_does_not_name_the_refused_setting(monkeypatch):
    """UL-CARD-6: on Windows the reason offers the setting as a way out; here it would only close Unreal again."""
    enable_unreal(monkeypatch, sampler=FakeSampler(never_succeeded=True))
    pin_system(monkeypatch, LINUX)
    monkeypatch.setattr(posix_facts, 'current', FakeFacts(uid=WORKER))
    monkeypatch.setenv(VARIABLE, '1')
    monkeypatch.setattr(config_unreal, 'VRAM_MB', 0)
    assert capabilities.snapshot()['disabled_reason'] == 'no GPU memory reading on this machine (see the worker log)'


def test_a_system_without_a_record_never_gets_another_systems_rules(monkeypatch):
    """#749: asking for its rules is an error that names it."""
    pin_system(monkeypatch, MACOS)
    assert system_table.find() is None
    with pytest.raises(system_table.UnknownSystemError, match='macOS'):
        system_table.current()


@pytest.mark.parametrize('record', system_table.RECORDS.values(), ids=lambda record: record.name)
def test_a_record_agrees_with_itself(record):
    """#749: what is read or trimmed in the profile lies in folders the profile has, and no switch is shared."""
    def inside(parts):
        return any(parts[:len(folder)] == folder for folder in record.profile_folders)
    named = [record.csv_folder, record.temp_folder, record.profile_zen, *record.config_layers, *record.log_folders,
             *(parts for parts, _text in record.profile_files), *(parts for _key, parts, _label in record.known_folders)]
    assert [parts for parts in named if not inside(parts) and parts != ('home',)] == []
    own = {flag.lower() for flag in record.start_flags + record.card_flags}
    assert own and system_table.foreign_flags(record).isdisjoint(own)
