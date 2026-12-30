# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's number for one start, and what follows without it (UL-CARD-2, UL-CARD-3, UL-CARD-6)."""
import functools
import threading
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.cards import store, vulkan_state
from sethlans_worker_agent.cards.alert_records import ALERT_KINDS
from sethlans_worker_agent.cards.vulkan_map import VulkanDevice, VulkanMap
from sethlans_worker_agent.unreal_executor import (
    adapter_log, command, job_flow, launch_env, phases, profile_leftovers, vulkan_launch)
from sethlans_worker_agent.unreal_executor.adapter_choice import Choice
from sethlans_worker_agent.unreal_executor.outcomes import Cancelled, LocalConflict
from sethlans_worker_agent.unreal_executor.summary import Summary
from tests._unreal_system import LINUX, pin_system

from ._executor_fakes import params

CARD, OTHER = 'pci:0000:23:00.0', 'pci:0000:03:00.0'
ENV = {'NODEVICE_SELECT': '1'}
CHOICE = Choice(42, CARD, 'Card', None, 0x1002, 0x744C)


@pytest.fixture(autouse=True)
def _clean():
    vulkan_state.reset_for_tests()
    yield
    vulkan_state.reset_for_tests()


def maker(*keys, **fields):
    devices = tuple(VulkanDevice(n, key, 0x1002, 0x744C, 2, 'Card', 3, 1, '') for n, key in enumerate(keys))
    asked = []

    def make(env, cwd):
        asked.append((env, cwd))
        return VulkanMap(devices, **fields)
    make.asked = asked
    return make


def test_every_start_asks_again_in_its_own_environment():
    """UL-CARD-2: the number of an earlier start is never used again."""
    make = maker(OTHER, None, CARD)
    entry, count = vulkan_launch.entry_for_start(CARD, 'Card', ENV, '/p', make=make)
    assert (entry.index, count) == (2, 3) and make.asked == [(ENV, '/p')]
    assert vulkan_launch.entry_for_start(CARD, 'Card', ENV, '/p', make=maker(CARD))[0].index == 0


@pytest.mark.parametrize('failing_alert', [False, True])
def test_a_card_that_is_not_listed_starts_nothing(failing_alert):
    """UL-CARD-3: no new work before the job is handed back, an alert, and no blame for the project."""
    alerts = []

    def add_alert(*args):
        alerts.append((args, vulkan_state.why_not(CARD)))
        if failing_alert:
            raise OSError('disk full')
    with pytest.raises(LocalConflict) as caught:
        vulkan_launch.entry_for_start(CARD, 'Card', ENV, '/p', make=maker(OTHER), add_alert=add_alert)
    assert caught.value.reason == 'local_conflict' and 'does not list' in caught.value.message
    (kind, key, name, detail), reason_then = alerts[0]
    assert (kind, key, name) == (adapter_log.MISMATCH, CARD, 'Card') and kind in ALERT_KINDS and 'does not list' in detail
    assert reason_then and vulkan_state.why_not(CARD)


def test_nothing_is_asked_after_a_stuck_driver():
    """UL-CARD-3: no second child beside one that cannot be ended."""
    with pytest.raises(LocalConflict):
        vulkan_launch.entry_for_start(CARD, 'Card', ENV, '/p', make=maker(problem='late', stuck=True),
                                      add_alert=lambda *args: None)
    make = maker(CARD)
    with pytest.raises(LocalConflict, match='does not answer'):
        vulkan_launch.entry_for_start(CARD, 'Card', ENV, '/p', make=make)
    assert not make.asked


def test_the_chosen_card_gets_the_number_of_this_start(monkeypatch):
    """UL-CARD-2: asked in the start's own environment and folder, after an earlier project's settings are gone."""
    pin_system(monkeypatch, LINUX)
    cleaned = []
    monkeypatch.setattr(profile_leftovers, 'remove', lambda profile, trash: cleaned.append(profile) or '')
    ctx = command.context_for('/ue/UnrealEditor-Cmd', '/srv/uecache', 8668, slot=1)
    make = maker(OTHER, CARD)
    numbered = vulkan_launch.numbered(CHOICE, ctx, make=make)
    assert (numbered.key, numbered.index, numbered.entry.key, numbered.count) == (CARD, 1, CARD, 2)
    assert make.asked == [(launch_env.build('/srv/uecache/ueprofile-s1'), '/srv/uecache')]
    assert cleaned == ['/srv/uecache/ueprofile-s1']

    monkeypatch.setattr(profile_leftovers, 'remove', lambda profile, trash: 'could not move x to trash')
    with pytest.raises(LocalConflict, match='could not move x'):
        vulkan_launch.numbered(CHOICE, ctx, make=make)
    assert len(make.asked) == 1                 # no driver is loaded in a profile that is not clean


@pytest.mark.parametrize('stopping', [True, False])
def test_a_stop_of_the_worker_during_the_map_is_a_stop(monkeypatch, tmp_path, stopping):
    """#754: the stop may have ended the child: no failed try for the job, no alert about a driver."""
    pin_system(monkeypatch, LINUX)
    monkeypatch.setattr(profile_leftovers, 'remove', lambda profile, trash: '')
    alerts, shutdown = [], threading.Event()
    monkeypatch.setattr(store, 'add_alert', lambda *args: alerts.append(args))

    def make(env, cwd):
        if stopping:
            shutdown.set()
        return VulkanMap(problem='the check ended with SIGINT')
    monkeypatch.setattr(vulkan_launch, 'numbered', functools.partial(vulkan_launch.numbered, make=make))
    runner = phases.PhaseRunner(config=SimpleNamespace(), registry=None, job_dir=None, cancel=lambda: None,
                                shutdown_event=shutdown, sampler=None, run=None, prelaunch=None)
    ctx = command.context_for('/ue/UnrealEditor-Cmd', '/srv/uecache', 8668)
    flow = job_flow.UeFlow(params(), ctx, SimpleNamespace(output=tmp_path, logs=tmp_path), runner, Summary(), None, None,
                           'Demo.uproject', SimpleNamespace(profile=None, log_max_bytes=1024),
                           choose=lambda job_id, key=None: CHOICE)
    with pytest.raises(Cancelled if stopping else LocalConflict) as error:
        flow._adapter_ctx()
    assert len(alerts) == (0 if stopping else 1)
    assert not stopping or error.value.cause == 'shutdown'


def test_a_windows_choice_keeps_its_number():
    """UL-WIN-1: nothing is asked and nothing is removed."""
    choice, make = CHOICE._replace(index=3), maker(CARD)
    assert vulkan_launch.numbered(choice, None, make=make) is choice and not make.asked


def test_the_second_start_without_the_memory_proof_takes_the_card_out():
    """UL-CARD-6, #824: the job goes back both times; the first one raises no alert."""
    vulkan_state.note(maker(CARD)(ENV, '/p'), 0.0)
    alerts = []
    first = vulkan_launch.without_proof(CARD, 'Card', add_alert=lambda *args: alerts.append(args))
    assert first.reason == 'local_conflict' and not alerts and not vulkan_state.why_not(CARD)
    conflict = vulkan_launch.without_proof(CARD, 'Card', add_alert=lambda *args: alerts.append(args))
    assert conflict.reason == 'local_conflict' and alerts[0][:2] == (adapter_log.MISMATCH, CARD)
    assert vulkan_state.why_not(CARD) == vulkan_state.UNPROVEN


@pytest.mark.parametrize('info, text', [
    ('615.71.10', '615.71.10'),
    ('Mesa 26.2.4-arch1.1', 'Mesa-26.2.4-arch1.1'),
    ('Mesa 24.0.9-0ubuntu0.3 (LLVM 17.0.6) ' + 'x' * 40, 'Mesa-24.0.9-0ubuntu0.3-LLVM-17.0.6-xxxxx'),
    ('', None), (' ()\u0663', None),
])
def test_the_drivers_text_in_the_form_the_api_takes(info, text):
    """UL-CARD-5: letters, digits, dots and hyphens, 40 characters; nothing useful is unknown."""
    assert vulkan_launch.driver_text(info) == text
