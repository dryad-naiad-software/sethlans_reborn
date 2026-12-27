# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the worker tells the manager about its system and what it stopped offering (#751, UL-MGR-1, UL-MGR-3).
"""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import unreal_bridge, unreal_system
from sethlans_worker_agent.cards import unreal_cards, vulkan_state
from sethlans_worker_agent.unreal_executor import adapter_log, capabilities, job_params, not_offered, refused_projects
from sethlans_worker_agent.unreal_executor.adapter_choice import Choice
from tests._unreal_system import pin_system
from tests._unreal_worker_state import enable_unreal, unreal_runtime_reset  # noqa: F401
from tests.unit.worker.unreal._executor_fakes import job, outcome, params
from tests.unit.worker.unreal._linux_cards import CARD as SECOND
from tests.unit.worker.unreal._linux_cards import FIRST, GOOD_MAP, WITHOUT_CARD, machine_inventory, section

pytestmark = pytest.mark.usefixtures('unreal_runtime_reset')

CARD = 'pci:0000:23:00.0'
CHOICE = Choice(42, CARD, 'AMD Radeon RX 7900 XT', 1, 0x1002, 0x744C, None)


def _params(asset_id=12):
    raw = job()
    raw['asset']['id'] = asset_id
    return job_params.validate_job_data(raw)


@pytest.mark.parametrize('platform, expected', [('win32', 'windows'), ('linux', 'linux'), ('darwin', '')])
def test_the_report_names_the_system_with_unreal_on_or_off(monkeypatch, platform, expected):
    """#751, UL-MGR-1: the switched-off report too, and the fallback report, which cannot ask the system table."""
    enable_unreal(monkeypatch)
    monkeypatch.setattr(unreal_system, 'sys', SimpleNamespace(platform=platform))
    pin_system(monkeypatch, platform)
    assert unreal_system.current() == expected
    assert unreal_bridge._fallback_snapshot(ImportError('x'))['system'] == expected
    assert capabilities._disabled_by_config()['system'] == expected
    assert capabilities.snapshot()['system'] == expected


def test_a_card_mismatch_puts_the_asset_in_the_next_heartbeat(monkeypatch):
    """#751, UL-MGR-3: from the record that refuses the project; a launch on the right card reports nothing."""
    enable_unreal(monkeypatch)
    p = _params()
    runner = SimpleNamespace(project=refused_projects.project_key(p), asset_id=p.asset_id,
                             disable_until_restart=lambda reason: None, add_alert=lambda *a: True)
    right = SimpleNamespace(**{**vars(outcome()), 'adapter_chosen': 1})
    wrong = SimpleNamespace(**{**vars(outcome()), 'adapter_chosen': 0})
    try:
        assert adapter_log.check_run(right, CHOICE, runner) is None
        assert capabilities.snapshot()['refused_assets'] == []
        assert adapter_log.check_run(wrong, CHOICE, runner) is not None
        assert capabilities.snapshot()['refused_assets'] == [12]
        # Another asset of the same archive is declined for the same record, and reported then.
        assert refused_projects.refusal(_params(asset_id=30))
        assert capabilities.snapshot()['refused_assets'] == [12, 30]
    finally:
        adapter_log.reset_for_tests()


def test_stopped_cards_are_reported_until_the_restart(monkeypatch):
    """#751, UL-MGR-3."""
    enable_unreal(monkeypatch)
    not_offered.stop_card(CARD)
    not_offered.stop_card(CARD)
    assert capabilities.snapshot()['stopped_cards'] == [CARD]


@pytest.mark.parametrize('asked, unproven, expected', [
    (None, (), []),                               # before the first map nothing is known
    (GOOD_MAP, (), []),
    (WITHOUT_CARD, (), [SECOND]),
    (GOOD_MAP, (FIRST,), [FIRST]),
], ids=['no map', 'right', 'not in the list', 'no proof'])
def test_a_card_vulkan_or_its_last_start_leave_out_is_reported(monkeypatch, asked, unproven, expected):
    """UL-MGR-3, UL-CARD-3, UL-CARD-6: so the manager plans nothing for it; only while it is out."""
    enable_unreal(monkeypatch)
    unreal_cards.reset_for_tests()
    monkeypatch.setattr(unreal_cards, 'current_usable',
                        lambda cached_only=False: unreal_cards.usable(section(), machine_inventory()))
    try:
        if asked is not None:
            vulkan_state.note(asked, 0.0)
        for key in unproven:
            vulkan_state.unproven(key)
        assert capabilities.snapshot()['stopped_cards'] == expected
        vulkan_state.note(GOOD_MAP, 1.0)
        for key in unproven:
            vulkan_state.proven(key)
        assert capabilities.snapshot()['stopped_cards'] == []
    finally:
        unreal_cards.reset_for_tests()


def test_more_refused_assets_than_the_report_holds_turns_unreal_off(monkeypatch):
    """#751, UL-MGR-3: a cut list would hide the rest, so the worker offers no Unreal at all."""
    enable_unreal(monkeypatch)
    full = tuple(range(1, not_offered.MAX_REFUSED_ASSETS + 1))
    monkeypatch.setattr(not_offered, 'refused_assets', lambda: full)
    assert capabilities.snapshot()['enabled'] is True
    monkeypatch.setattr(not_offered, 'refused_assets', lambda: full + (500,))
    report = capabilities.snapshot()
    assert report['enabled'] is False and report['disabled_reason'] == not_offered.TOO_MANY_REASON
    assert len(report['refused_assets']) == not_offered.MAX_REFUSED_ASSETS


@pytest.mark.parametrize('sent', [None, 0, -3, True, '12'])
def test_an_unusable_asset_id_is_not_reported(sent):
    """#751: the id only feeds the report, so a poll answer without a usable one still renders."""
    assert _params(asset_id=sent).asset_id is None and params().asset_id is None
