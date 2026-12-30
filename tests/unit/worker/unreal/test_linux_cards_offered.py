# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which cards of a Linux worker are offered for Unreal, and what people and the manager see (UL-CARD-1, UL-CARD-3)."""
import dataclasses
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import config_unreal
from sethlans_worker_agent.cards import (
    matching, os_probe, screens, startup_log, store, unreal_cards, unreal_memory, vulkan_state)
from sethlans_worker_agent.cards import inventory as inventory_module
from sethlans_worker_agent.cards import warnings as card_warnings
from sethlans_worker_agent.gpu_memory.types import Asked, GpuMemoryReading, make_gpu
from sethlans_worker_agent.unreal_executor import adapter_choice, capabilities, runtime, vram
from sethlans_worker_agent.unreal_executor.outcomes import LocalConflict
from tests._unreal_system import LINUX, WINDOWS, pin_system

from ._linux_cards import CARD, FIRST, GOOD_MAP, NAME, WITHOUT_CARD, machine_inventory, section

CLAIM = 'a' * 32


@pytest.fixture(autouse=True)
def _clean():
    unreal_cards.reset_for_tests()
    adapter_choice.reset_for_tests()
    yield
    unreal_cards.reset_for_tests()
    adapter_choice.reset_for_tests()


@pytest.fixture
def machine(monkeypatch):
    """The two cards behind ``adapter_choice.choose``."""
    monkeypatch.setattr(store, 'snapshot', section)
    monkeypatch.setattr(os_probe, 'probe', lambda: ())
    monkeypatch.setattr(startup_log, 'cached_blender_list', lambda: (None, None))
    found = machine_inventory()
    monkeypatch.setattr(inventory_module, 'build', lambda *args: found)
    monkeypatch.setattr(screens, 'marked', lambda inv: inv)


def keys(found):
    return [card.key for card in found[0]]


def test_a_card_is_offered_once_vulkan_lists_it():
    """UL-CARD-1: a ticked card has no DXGI number here; the memory reader measures it, claims wait for the map."""
    inv = machine_inventory()
    assert keys(unreal_cards.usable(section(), inv)) == [FIRST, CARD]
    assert unreal_cards.evaluate(section(), inv) == ((), unreal_cards.VULKAN_REASON.format(why=vulkan_state.NO_MAP))
    vulkan_state.note(GOOD_MAP, 0.0)
    assert keys(unreal_cards.evaluate(section(), inv)) == [FIRST, CARD]
    vulkan_state.note(WITHOUT_CARD, 1.0)
    assert keys(unreal_cards.evaluate(section(), inv)) == [FIRST]
    assert 'does not list' in unreal_cards.evaluate(section(CARD), inv)[1]


def test_a_windows_card_without_a_dxgi_number_is_still_none_for_unreal():
    """UL-WIN-1: only a card the Linux probe listed goes by its PCI address."""
    inv = machine_inventory()
    inv = dataclasses.replace(inv, cards=tuple(dataclasses.replace(card, by_vulkan=False) for card in inv.cards))
    assert unreal_cards.usable(section(), inv) == ((), unreal_cards.NONE_USABLE_REASON)


def test_the_worker_page_says_why_a_card_is_out():
    """UL-CARD-3, UL-CARD-6; nothing on a worker that never asked Vulkan (Unreal off)."""
    result = matching.evaluate(section(), machine_inventory())
    assert not card_warnings.unreal_card_warnings(result)
    vulkan_state.note(WITHOUT_CARD, 0.0)
    vulkan_state.unproven(FIRST)
    vulkan_state.unproven(FIRST)
    first, second = card_warnings.unreal_card_warnings(result)
    assert first['key'] == FIRST and vulkan_state.UNPROVEN in first['text'] and '03:00.0' in first['text']
    assert second['key'] == CARD and 'does not list' in second['text']
    assert all(len(text['text']) <= card_warnings.MAX_TEXT for text in (first, second))
    unreal_memory.note(GpuMemoryReading(1.0, 'fake', (), measures_card=True, asked=Asked((FIRST, CARD), frozenset())))
    assert not card_warnings.unreal_card_warnings(result)       # that text says it already


def test_the_heartbeat_leaves_the_card_out_unless_a_claim_holds_it(monkeypatch, machine):
    """UL-CARD-3: the manager plans nothing for it, but takes the result of the job that is on it."""
    found = GpuMemoryReading(1.0, 'fake', tuple(make_gpu(n, 'Card', 20464, 500, 100, key) for n, key in
                             enumerate((FIRST, CARD))), measures_card=True, per_pid={FIRST: {}, CARD: {}},
                             asked=Asked((FIRST, CARD), frozenset()))
    monkeypatch.setattr(config_unreal, 'ENABLED', True)
    monkeypatch.setattr(runtime, 'startup', lambda: None)
    monkeypatch.setattr(runtime, 'sampler', lambda: SimpleNamespace(latest=lambda: found))

    def reported():
        return [gpu['card_key'] for gpu in capabilities.gpu_memory_payload()['gpus']]
    vulkan_state.note(GOOD_MAP, 0.0)
    adapter_choice.choose(9, key=CARD, claim_id=CLAIM)
    vulkan_state.unproven(CARD)
    vulkan_state.unproven(CARD)
    assert reported() == [FIRST, CARD]
    adapter_choice.forget(CLAIM)
    assert reported() == [FIRST]


@pytest.mark.parametrize('platform, kept', [(LINUX, True), (WINDOWS, False)])
def test_a_running_start_keeps_its_readings_when_its_card_is_unticked(monkeypatch, machine, platform, kept):
    """UL-CARD-6: else a finished render had no proof and a healthy card was out; Windows as before (UL-WIN-1)."""
    pin_system(monkeypatch, platform)
    vram.reset_for_tests()
    vulkan_state.note(GOOD_MAP, 0.0)
    adapter_choice.choose(9, key=CARD, claim_id=CLAIM)
    monkeypatch.setattr(store, 'snapshot', lambda: section(FIRST))      # CARD is unticked now
    whole = GpuMemoryReading(1.0, 'fake', tuple(make_gpu(n, NAME, 20464, 900, 800, key) for n, key in
                             enumerate((FIRST, CARD))), measures_card=True,
                             per_pid={FIRST: {7: 0}, CARD: {7: 800}}, asked=Asked((FIRST, CARD), frozenset({7})))

    def job_reading(generation):
        ticked = unreal_cards.usable(section(FIRST), inventory_module.build())
        return vram.only_card(vram.take_reading(0, read=lambda pids: whole, cards=lambda: vram.unreal_card_set(
            current=lambda: ticked, generation=lambda: generation)), CARD)
    found = job_reading(1)
    assert (found is not None) is kept
    if kept:
        assert found.asked.keys == (FIRST, CARD) and found.per_pid[CARD] == {7: 800}
        assert found.gpus[0].card_kind                                  # a memory test's report names it
    assert keys(unreal_cards.evaluate(section(FIRST), inventory_module.build())) == [FIRST]      # no new job gets it
    adapter_choice.forget(CLAIM)
    assert job_reading(2) is None
    vram.reset_for_tests()


def test_a_held_card_is_not_lost_to_an_older_map(machine):
    """UL-CARD-2: the start asks Vulkan itself; another start's failed map must not send a running job back."""
    vulkan_state.note(WITHOUT_CARD, 0.0)
    choice = adapter_choice.choose(9, key=CARD, claim_id=CLAIM)
    assert (choice.key, choice.index, choice.entry) == (CARD, None, None)
    assert adapter_choice.choose(9, claim_id=CLAIM).key == FIRST        # without a held card: one that is offered
    unreal_memory.note(GpuMemoryReading(1.0, 'fake', (), measures_card=True, asked=Asked((CARD,), frozenset())))
    with pytest.raises(LocalConflict):
        adapter_choice.choose(9, key=CARD, claim_id=CLAIM)
