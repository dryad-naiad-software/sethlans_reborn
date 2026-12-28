# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker poll parameters with Unreal (Unreal foundation FR-WD-9, FR-WX-7,
FR-WX-13, NF-6, AC-9, AC-21, AC-33; FR-T-7 ``test_unreal_poll_params.py``).

Real ``job_processor._build_poll_params`` -> ``unreal_bridge`` ->
capabilities -> share state, with a real ``WorkerCapacity``. Unreal is asked
for while an Unreal card is free (render per card FR-PC-CAP-5); the Unreal
cards in use (``unreal_cards.current_keys``) are the two fake cards.
"""
import pytest

from sethlans_worker_agent import config_unreal, job_processor, system_monitor
from sethlans_worker_agent.cards import unreal_cards
from tests._unreal_worker_state import (  # noqa: F401
    BUILD_58, enable_unreal, reachable, unreal_runtime_reset,
)
from tests.unit.worker.executors._fakes import install_capacity, key, reset_executor_state

pytestmark = pytest.mark.usefixtures('unreal_runtime_reset')

PREFS = ['GPU', 'CPU', 'ANY']
TODAY = {
    'status': 'QUEUED', 'assigned_worker__isnull': 'true',
    'device_prefs': 'GPU,CPU,ANY', 'available_versions': '4.2.1,4.5.0',
}
SHARE = r'\\nas.lan\sethlans'


@pytest.fixture(autouse=True)
def _unreal_cards(monkeypatch):
    monkeypatch.setattr(unreal_cards, 'current_keys', lambda cached_only=True: (key(0), key(1)))


@pytest.fixture(autouse=True)
def _blenders(mocker):
    reset_executor_state()
    mocker.patch(
        'sethlans_worker_agent.job_processor.tool_manager_instance.scan_for_local_blenders',
        return_value=[{'version': '4.2.1'}, {'version': '4.5.0'}],
    )
    mocker.patch.object(system_monitor, '_answered_blenders', frozenset({'4.2.1', '4.5.0'}))  # the manager knows both (#400)
    mocker.patch.object(system_monitor, '_versions_ready', True)  # a required version is installed (#776)
    saved = job_processor._capacity
    yield
    job_processor._capacity = saved
    reset_executor_state()


def _params():
    """The poll parameters without ``free_devices`` (the tail rule's, TL-7; checked on its own below)."""
    params = job_processor._build_poll_params(PREFS)
    params.pop('free_devices', None)
    return params


def test_disabled_is_byte_identical_to_today(monkeypatch):
    monkeypatch.setattr(config_unreal, 'ENABLED', False)
    install_capacity(gpu_slot_count=2, cpu_slot_count=1)
    full = job_processor._build_poll_params(PREFS)
    assert full.pop('free_devices') == f'{key(0)},{key(1)},cpu'  # TL-7: the free cards, then cpu, after today's keys
    assert full == TODAY and list(full) == list(TODAY)


def test_enabled_idle_and_reachable_asks_for_unreal(monkeypatch):
    enable_unreal(monkeypatch, share=SHARE, share_state=reachable(SHARE))
    install_capacity(gpu_slot_count=1, cpu_slot_count=1)
    assert _params() == dict(TODAY, renderers='BLENDER,UNREAL', unreal_builds=BUILD_58)


def test_enabled_with_a_free_card_beside_blender_asks_for_unreal(monkeypatch):
    """Render per card: a Blender GPU job on one card leaves the other to Unreal."""
    enable_unreal(monkeypatch, share=SHARE, share_state=reachable(SHARE))
    cap = install_capacity(gpu_slot_count=2, cpu_slot_count=1)
    cap.reserve_for_job(41, 'GPU')
    assert 'renderers' in _params()


def test_enabled_but_no_free_card_or_a_cpu_job_is_byte_identical(monkeypatch):
    """Every Unreal card held, or a Blender CPU job running: no UNREAL."""
    enable_unreal(monkeypatch, share=SHARE, share_state=reachable(SHARE))
    cap = install_capacity(gpu_slot_count=2, cpu_slot_count=1)
    cap.reserve_for_job(41, 'GPU')
    cap.reserve_unreal_card(42, key(1))
    assert _params() == TODAY
    cap.release_slot(41)
    cap.release_slot(42)
    cap.reserve_for_job(43, 'CPU')
    assert _params() == TODAY
    cap.release_slot(43)
    assert 'renderers' in _params()


def test_share_unconfigured_is_byte_identical(monkeypatch):
    enable_unreal(monkeypatch, share='')
    install_capacity()
    assert _params() == TODAY


def test_share_unreachable_is_byte_identical(monkeypatch):
    enable_unreal(monkeypatch, share=SHARE, share_state=reachable(SHARE, ok=False))
    install_capacity()
    assert _params() == TODAY


def test_share_check_not_finished_yet_is_byte_identical(monkeypatch):
    """Real share state before the first check result: unreachable (FR-WC-7)."""
    enable_unreal(monkeypatch, share=SHARE)
    install_capacity()
    assert _params() == TODAY


def test_unreal_disabled_for_a_reason_is_byte_identical(monkeypatch):
    enable_unreal(monkeypatch, share=SHARE, share_state=reachable(SHARE), symlink_eval=True)
    install_capacity()
    assert _params() == TODAY


@pytest.mark.parametrize('enabled', [False, True])
def test_never_sends_ordering(monkeypatch, enabled):
    if enabled:
        enable_unreal(monkeypatch, share=SHARE, share_state=reachable(SHARE))
    else:
        monkeypatch.setattr(config_unreal, 'ENABLED', False)
    install_capacity()
    assert 'ordering' not in _params()
