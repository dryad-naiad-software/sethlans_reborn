# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which cards take new Unreal work on Vulkan (UL-CARD-1, UL-CARD-3, UL-CARD-6)."""
import pytest

from sethlans_worker_agent.cards import vulkan_state
from sethlans_worker_agent.cards.vulkan_map import NO_LIBRARY, VulkanDevice, VulkanMap

CARD, OTHER = 'pci:0000:23:00.0', 'pci:0000:03:00.0'


@pytest.fixture(autouse=True)
def _clean():
    vulkan_state.reset_for_tests()
    yield
    vulkan_state.reset_for_tests()


def listing(*keys):
    return VulkanMap(tuple(VulkanDevice(n, key, 0x1002, 0x744C, 2, 'Card', 3, 1, '') for n, key in enumerate(keys)))


def test_a_card_is_offered_while_the_newest_map_lists_it_once():
    """UL-CARD-1, UL-CARD-3: out with a map that is not right, back with the next right one."""
    assert vulkan_state.why_not(CARD) == vulkan_state.NO_MAP
    for found, words in ((listing(OTHER, CARD), ''), (listing(OTHER), 'does not list'), (listing(CARD, CARD), '2 times'),
                         (VulkanMap(problem=NO_LIBRARY), NO_LIBRARY), (listing(CARD), '')):
        vulkan_state.note(found, 0.0)
        reason = vulkan_state.why_not(CARD)
        assert words in reason and bool(reason) == bool(words)


def test_a_card_without_a_proof_needs_a_proof_not_a_map():
    """UL-CARD-6: a job handed back must not find the same card at once and use up its tries.

    #824: one start without a proof can be chance, the second in a row takes the card out; each card counts alone."""
    vulkan_state.note(listing(CARD, OTHER), 0.0)
    assert not vulkan_state.unproven(CARD) and not vulkan_state.unproven(OTHER) and not vulkan_state.why_not(CARD)
    vulkan_state.proven(CARD)
    assert not vulkan_state.unproven(CARD) and not vulkan_state.why_not(CARD)
    assert vulkan_state.unproven(CARD)
    vulkan_state.note(listing(CARD, OTHER), 1.0)
    assert vulkan_state.why_not(CARD) == vulkan_state.UNPROVEN and not vulkan_state.why_not(OTHER)
    vulkan_state.proven(CARD)
    assert not vulkan_state.why_not(CARD)


def test_graphics_built_into_the_processor_are_left_out():
    """UL-CARD-3: of a tested make too; no map can change that, so none is asked for."""
    vulkan_state.note(VulkanMap((listing(CARD).devices[0]._replace(type=1), listing(CARD, OTHER).devices[1])), 0.0)
    assert vulkan_state.why_not(CARD) == vulkan_state.left_out(CARD) == vulkan_state.BUILT_IN
    assert not vulkan_state.why_not(OTHER) and not vulkan_state.refresh_due([CARD, OTHER], 999.0)


def test_a_new_map_is_wanted_only_while_a_ticked_card_is_missing():
    """UL-CARD-3: once a minute; nothing is asked while all is well."""
    assert vulkan_state.refresh_due([CARD], 0.0)
    vulkan_state.note(listing(OTHER), 100.0)
    assert not vulkan_state.refresh_due([CARD], 159.0) and vulkan_state.refresh_due([CARD], 160.0)
    assert not vulkan_state.refresh_due([OTHER], 999.0)


def test_a_driver_that_cannot_be_ended_stops_every_card_until_a_restart():
    """UL-CARD-3: the next child could hang the same way."""
    vulkan_state.note(VulkanMap(problem='late', stuck=True), 0.0)
    vulkan_state.note(listing(CARD), 1.0)
    assert vulkan_state.stuck() and vulkan_state.why_not(CARD) == vulkan_state.STUCK
    assert not vulkan_state.refresh_due([CARD], 999.0)


def test_the_driver_of_a_card_is_known_from_the_newest_right_map():
    """#755, UL-PIC-3: nothing before the first map, or from a map that does not list the card once."""
    assert vulkan_state.entry(CARD) is None
    vulkan_state.note(listing(OTHER, CARD), 0.0)
    assert (vulkan_state.entry(CARD).index, vulkan_state.entry(OTHER).index) == (1, 0)
    for found in (listing(OTHER), listing(CARD, CARD), VulkanMap(problem=NO_LIBRARY)):
        vulkan_state.note(found, 1.0)
        assert vulkan_state.entry(CARD) is None
