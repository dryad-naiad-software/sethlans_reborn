# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""On Linux only cards of a make that real renders were right on take Unreal work (UL-CARD-3, #811, #815)."""
import dataclasses
import logging
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import config_compute, unreal_bridge
from sethlans_worker_agent.cards import inventory, matching, os_probe, unreal_cards, vulkan_state
from sethlans_worker_agent.cards import warnings as card_warnings
from sethlans_worker_agent.cards.os_probe import OsCard
from sethlans_worker_agent.cards.vulkan_map import VulkanDevice, VulkanMap
from sethlans_worker_agent.gpu_memory.types import Asked, GpuMemoryReading, make_gpu
from sethlans_worker_agent.unreal_executor import capabilities, posix_facts, runtime, vram, vulkan_refresh
from tests._unreal_system import LINUX, WINDOWS, pin_system
from tests._unreal_worker_state import enable_unreal, unreal_runtime_reset  # noqa: F401

from ..executors._fakes import fail_imports
from ._posix_fakes import WORKER, FakeFacts

pytestmark = pytest.mark.usefixtures('unreal_runtime_reset')

FIRST, SECOND = 'pci:0000:03:00.0', 'pci:0000:23:00.0'
NVIDIA, AMD, INTEL, OTHER, UNKNOWN = 0x10DE, 0x1002, 0x8086, 0x1ED5, None
REASON = "Unreal on Linux has not been tested on {} yet, so this card takes no Unreal work."
PAGE_TEXT = 'has not been tested yet on the make of the ticked graphics cards'


@pytest.fixture()
def computer(monkeypatch):
    """``computer(system, makes, ticked, built_in)``: its cards, all right in Vulkan's list, behind every reader of the
    choice; ``built_in`` are graphics of the processor."""
    decided = unreal_cards.disabled_reason

    def build(system, makes, ticked=(FIRST, SECOND), built_in=()):
        enable_unreal(monkeypatch)
        monkeypatch.setattr(unreal_cards, 'disabled_reason', decided)
        pin_system(monkeypatch, system)
        monkeypatch.setattr(posix_facts, 'current', FakeFacts(uid=WORKER))   # whoever runs the tests, also root
        monkeypatch.delenv('SETHLANS_UNREAL_LINUX_TEST', raising=False)
        monkeypatch.setattr(os_probe, '_logged', set())
        keys = (FIRST, SECOND)[:len(makes)]
        linux = system == LINUX
        inv = inventory.build(tuple(
            OsCard(key, 'Example Card', make, 0x2C02, by_vulkan=linux, dxgi_index=None if linux else n)
            for n, (key, make) in enumerate(zip(keys, makes))), None, platform_name=system)
        section = config_compute.ComputeSection(method='cpu', cards=tuple(
            {'key': key, 'vendor_id': make, 'device_id': 0x2C02, 'revision_id': None, 'name': 'Example Card'}
            for key, make in zip(keys, makes) if key in ticked))
        monkeypatch.setattr(unreal_cards, '_decide', lambda rule, cached_only: rule(section, inv))
        vulkan_state.note(VulkanMap(tuple(VulkanDevice(n, key, make or 0, 0x2C02, 1 if key in built_in else 2,
                                                       'Example Card', 4, 1, '')
                                          for n, (key, make) in enumerate(zip(keys, makes)))), 0.0)
        return SimpleNamespace(section=section, inv=inv, result=matching.evaluate(section, inv))
    unreal_cards.reset_for_tests()
    yield build
    unreal_cards.reset_for_tests()


def agreed(keys):
    """The cards offered to a claim, those in the heartbeat's memory figures and those not reported as stopped."""
    reading = GpuMemoryReading(1.0, 'fake', tuple(make_gpu(n, 'Example Card', 16303, 500, 100, key)
                                                  for n, key in enumerate(keys)),
                               measures_card=True, per_pid={key: {} for key in keys}, asked=Asked(tuple(keys), frozenset()))
    left = vram.without_unread(reading)
    figures = [gpu.card_key for gpu in left.gpus] if left is not None else []
    stopped = capabilities.snapshot()['stopped_cards']
    claims = list(unreal_cards.current_keys())
    assert claims == figures == [key for key in keys if key not in stopped]
    return claims


@pytest.mark.parametrize('make', [NVIDIA, AMD])
def test_a_tested_make_takes_unreal_work(computer, make):
    """UL-CARD-3: both cards of the computer."""
    machine = computer(LINUX, (make, make))
    assert agreed((FIRST, SECOND)) == [FIRST, SECOND]
    assert capabilities.snapshot()['enabled'] is True
    assert card_warnings.unreal_card_warnings(machine.result) == []


@pytest.mark.parametrize('make, named', [
    (INTEL, 'Intel cards'), (OTHER, 'cards of this make'), (UNKNOWN, 'cards of this make')])
def test_a_card_of_another_make_takes_none_and_everybody_says_why(computer, caplog, make, named):
    """UL-CARD-3: claim, report, memory figures, card note, page and log; an unknown make counts as not tested."""
    machine = computer(LINUX, (make,))
    with caplog.at_level(logging.WARNING):
        assert agreed((FIRST,)) == []
        report = capabilities.snapshot()
    reason = REASON.format(named)
    assert (report['enabled'], report['disabled_reason']) == (False, reason)
    assert [record.getMessage().endswith(reason) for record in caplog.records if FIRST in record.getMessage()] == [True]
    (note,) = card_warnings.unreal_card_warnings(machine.result)
    assert note['key'] == FIRST and note['text'].endswith(reason) and len(note['text']) <= card_warnings.MAX_TEXT
    assert any(PAGE_TEXT in text['text'] for text in unreal_bridge.page_notes())


def _break_the_make(monkeypatch):
    def broken(card):
        raise RuntimeError('no make')
    monkeypatch.setattr('sethlans_worker_agent.cards.brand.brand', broken)


def test_a_card_whose_make_cannot_be_judged_takes_none_and_everybody_says_why(computer, caplog, monkeypatch):
    """#811: an unexpected error must not open the card; the log has it once."""
    machine = computer(LINUX, (NVIDIA,))
    with monkeypatch.context() as broken:
        _break_the_make(broken)
        with caplog.at_level(logging.WARNING):
            assert agreed((FIRST,)) == []
            report = capabilities.snapshot()
        reason = unreal_bridge.MAKE_NOT_CHECKED
        assert (report['enabled'], report['disabled_reason']) == (False, reason)
        assert len([record for record in caplog.records if 'no make' in record.getMessage()]) == 1
        (note,) = card_warnings.unreal_card_warnings(machine.result)
        assert note['key'] == FIRST and note['text'].endswith(reason)
        assert any('could not check whether Unreal works' in text['text'] for text in unreal_bridge.page_notes())
    assert unreal_bridge.untested_make(machine.inv.cards[0]) == ''     # asked again, so the card comes back


def test_windows_never_asks_for_the_make(computer, monkeypatch):
    """#811, UL-WIN-1: no card can be refused over a question that does not matter there."""
    computer(WINDOWS, (NVIDIA,))
    _break_the_make(monkeypatch)
    assert agreed((FIRST,)) == [FIRST] and capabilities.snapshot()['enabled'] is True


def test_a_worker_without_unreal_is_not_alarmed_when_the_unreal_code_cannot_load(computer, monkeypatch):
    """#811: the refusal shows only where somebody switched Unreal on."""
    machine = computer(LINUX, (NVIDIA,))
    monkeypatch.setattr('sethlans_worker_agent.config_unreal.ENABLED', False)
    fail_imports(monkeypatch, 'sethlans_worker_agent.unreal_executor.tested_makes')
    assert unreal_bridge.untested_make(machine.inv.cards[0]) == unreal_bridge.MAKE_NOT_CHECKED
    assert card_warnings.unreal_card_warnings(machine.result) == []
    assert capabilities.snapshot()['disabled_reason'] == capabilities.DISABLED_BY_CONFIG_REASON
    assert unreal_bridge.page_notes() == []


@pytest.mark.parametrize('reason, named', [
    (REASON.format('Intel cards'), 'Example Card XXXXX'),
    ('y' * 150, 'PCI 0000:03:00.0'),
], ids=['the name is cut', 'no room for a name'])
def test_a_long_card_name_does_not_push_the_reason_out(computer, monkeypatch, reason, named):
    """#811: the manager takes 200 characters, and why the card is left out is what counts."""
    machine = computer(LINUX, (INTEL,))
    card = dataclasses.replace(machine.inv.cards[0], name='Example Card ' + 'X' * 115)
    monkeypatch.setattr(unreal_bridge, 'untested_make', lambda card: reason)
    (note,) = card_warnings.unreal_card_warnings(SimpleNamespace(unreal_cards=(card,)))
    assert note['text'].endswith(': ' + reason) and len(note['text']) <= card_warnings.MAX_TEXT
    assert note['text'].startswith('Unreal does not render on ' + named) and '03:00.0' in note['text']


def test_blender_keeps_the_card(computer):
    """UL-CARD-3: only Unreal leaves it out; the choice and its state are those of any card."""
    machine = computer(LINUX, (INTEL,))
    assert machine.result.states == {FIRST: matching.OK}
    assert [card.key for card in unreal_cards.usable(machine.section, machine.inv)[0]] == [FIRST]


@pytest.mark.parametrize('ticked, offered', [((SECOND,), [SECOND]), ((FIRST,), [])], ids=['the tested one', 'the other'])
def test_two_makes_in_one_computer(computer, ticked, offered):
    """UL-CARD-3: a card nobody ticked, such as the processor's own graphics, is not spoken of."""
    machine = computer(LINUX, (INTEL, NVIDIA), ticked)
    assert list(unreal_cards.current_keys()) == offered
    report = capabilities.snapshot()
    assert report['stopped_cards'] == ([] if offered else [FIRST]) and report['enabled'] is bool(offered)
    assert len(card_warnings.unreal_card_warnings(machine.result)) == (0 if offered else 1)
    assert any(PAGE_TEXT in text['text'] for text in unreal_bridge.page_notes()) is not bool(offered)


def test_the_other_cards_go_on_beside_a_refused_one(computer, monkeypatch):
    """UL-CARD-3: per card, whatever else may one day allow two makes to be ticked together."""
    machine = computer(LINUX, (INTEL, NVIDIA))
    monkeypatch.setattr(unreal_cards, 'usable', lambda section, inv: (inv.cards, ''))
    monkeypatch.setattr(unreal_cards, 'current_usable', lambda cached_only=False: (machine.inv.cards, ''))
    assert agreed((FIRST, SECOND)) == [SECOND]
    assert runtime.status(runtime.installs()) == (True, '')
    assert vulkan_refresh._ticked_keys() == (SECOND,)       # no new card map every minute for the refused one


def test_the_variable_opens_the_other_makes_for_a_test(computer, monkeypatch):
    """UL-CARD-3: somebody has to render on them before they can be named as tested."""
    machine = computer(LINUX, (INTEL,))
    monkeypatch.setenv('SETHLANS_UNREAL_LINUX_TEST', '1')
    assert agreed((FIRST,)) == [FIRST] and capabilities.snapshot()['enabled'] is True
    assert card_warnings.unreal_card_warnings(machine.result) == []


@pytest.mark.parametrize('make', [INTEL, UNKNOWN])
def test_windows_takes_every_make_as_before(computer, make):
    """UL-WIN-1."""
    machine = computer(WINDOWS, (make,))
    assert agreed((FIRST,)) == [FIRST] and capabilities.snapshot()['enabled'] is True
    assert card_warnings.unreal_card_warnings(machine.result) == []


def test_nothing_is_said_while_unreal_is_switched_off(computer, monkeypatch):
    """UL-CARD-3: a computer that only renders Blender has no use for the note."""
    machine = computer(LINUX, (INTEL,))
    monkeypatch.setattr('sethlans_worker_agent.config_unreal.ENABLED', False)
    assert card_warnings.unreal_card_warnings(machine.result) == []


@pytest.mark.parametrize('card, ticked, offered', [
    (AMD, (FIRST, SECOND), [SECOND]), (AMD, (SECOND,), [SECOND]), (AMD, (FIRST,), []),
    (NVIDIA, (SECOND,), [SECOND]), (NVIDIA, (FIRST,), []), (NVIDIA, (FIRST, SECOND), [SECOND]),
], ids=['amd: both', 'amd: the card', 'amd: built-in', 'nvidia: the card', 'nvidia: built-in', 'nvidia: both'])
def test_amd_graphics_built_into_the_processor_never_take_unreal_work(computer, monkeypatch, card, ticked, offered):
    """UL-CARD-3: beside an AMD or an NVIDIA card, ticked or not (the pages refuse to save two makes)."""
    machine = computer(LINUX, (AMD, card), ticked, built_in=(FIRST,))
    monkeypatch.setenv('SETHLANS_UNREAL_LINUX_TEST', '1')       # that opens makes, not these
    report = capabilities.snapshot()
    assert list(unreal_cards.current_keys()) == offered and report['enabled'] is bool(offered)
    said = [FIRST] if FIRST in ticked else []
    assert report['stopped_cards'] == said
    notes = card_warnings.unreal_card_warnings(machine.result)
    assert [note['key'] for note in notes] == said and all('built into the processor' in note['text'] for note in notes)


def test_windows_asks_no_vulkan_about_built_in_graphics(computer):
    """UL-WIN-1: there a ticked one is offered as before, and its memory test decides."""
    computer(WINDOWS, (AMD,), built_in=(FIRST,))
    assert list(unreal_cards.current_keys()) == [FIRST] and capabilities.snapshot()['stopped_cards'] == []
