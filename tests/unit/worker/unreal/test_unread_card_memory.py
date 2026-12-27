# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A card whose memory use per process cannot be read is not offered for Unreal (UL-CARD-8) but stays measured for the
job that runs on it, and the reading's marks count the cards Unreal may use only (UL-MEM-1; #752).
"""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import config_unreal
from sethlans_worker_agent.cards import matching, unreal_cards, unreal_memory
from sethlans_worker_agent.cards import warnings as card_warnings
from sethlans_worker_agent.gpu_memory import nvidia_smi
from sethlans_worker_agent.gpu_memory.types import Asked, GpuMemoryReading, make_gpu
from sethlans_worker_agent.unreal_executor import adapter_choice, capabilities, pilot, runtime, spill, vram
from sethlans_worker_agent.unreal_executor.runner_types import VramTrace
from sethlans_worker_agent.utils import helper_process
from sethlans_worker_agent.web_ui import cards_cache
from tests.unit.worker.unreal._card_machine import CardMachine, adapter, key
from tests.unit.worker.unreal._executor_fakes import phase_run

A03, A23 = '0000:03:00.0', '0000:23:00.0'
KEYS = (key(A03), key(A23))
ADDRESS_03, ADDRESS_23 = (0, 0x03, 0, 0), (0, 0x23, 0, 0)


def reading(*read, asked=True, at=1.0, used=500, outside=()):
    """A reading of both cards in which only the cards ``read`` have a figure per process (``outside``: also
    one for the memory outside the card)."""
    gpus = tuple(make_gpu(index, f'Card {index}', 16384, used, 100 if card in read else None, card)
                 for index, card in enumerate(KEYS))
    return GpuMemoryReading(at, 'fake', gpus, measures_card=True, measures_process=len(read) == len(KEYS),
                            measures_shared=len(outside) == len(KEYS),
                            per_pid_shared={card: {7: 1} for card in outside} or None,
                            per_pid={card: {7: 100} for card in read} or None,
                            asked=Asked(KEYS, frozenset({7})) if asked else None)


@pytest.fixture
def machine(monkeypatch):
    return CardMachine(monkeypatch, [adapter(0, A03), adapter(1, A23)], ticked=[A03, A23])


def offered(machine):
    cards, reason = unreal_cards.evaluate(machine.section(), machine.inventory())
    return [card.key for card in cards], reason


def take(found, cards):
    return vram.take_reading(0, clock=lambda: 2.0, read=lambda pids: found, cards=lambda: frozenset(cards))


class TestOffer:

    def test_the_unread_card_is_left_out_and_comes_back(self, machine):
        """UL-CARD-8: the sampler still looks at a card that is not offered."""
        take(reading(KEYS[1]), {ADDRESS_23})
        assert offered(machine) == ([KEYS[1]], '')
        take(reading(*KEYS), {ADDRESS_23})
        assert offered(machine) == (list(KEYS), '')

    def test_with_no_card_left_the_reason_is_the_one_unreal_is_off_for(self, machine):
        unreal_memory.note(reading())
        assert offered(machine) == ([], unreal_memory.REASON)
        assert len(unreal_memory.REASON) <= capabilities.MAX_REASON_LENGTH and unreal_memory.REASON.isascii()

    @pytest.mark.parametrize('unread_at, taken_away', [
        ((2.0, 3.0, 4.0, 5.0), False), ((2.0, 3.0, 60.9), False), ((30.0, 61.0), False), ((2.0, 3.0, 61.0), True)],
        ids=['a few seconds of a render', 'under a minute', 'two samples', 'three samples and a minute'])
    def test_a_card_that_was_read_is_taken_away_late(self, machine, unread_at, taken_away):
        """UL-CARD-8: a render samples about once a second, so the number of failed samples alone says little."""
        unreal_memory.note(reading(*KEYS, at=1.0))
        for at in unread_at:
            assert offered(machine) == (list(KEYS), '')
            unreal_memory.note(reading(at=at))
        assert offered(machine) == (([], unreal_memory.REASON) if taken_away else (list(KEYS), ''))

    def test_a_figure_in_between_starts_the_minute_again(self, machine):
        for found in (reading(*KEYS, at=1.0), reading(at=2.0), reading(at=3.0), reading(*KEYS, at=50.0),
                      reading(at=60.0), reading(at=70.0), reading(at=100.0)):
            unreal_memory.note(found)
        assert offered(machine) == (list(KEYS), '')

    @pytest.mark.parametrize('found, left', [(reading(*KEYS), []), (reading(*KEYS, asked=False), list(KEYS))])
    def test_with_nvidia_smi_stuck_no_card_it_was_asked_for_is_offered(self, machine, monkeypatch, found, left):
        """UL-PROC-3: no minute of failed samples first, and no way back; a Windows reading changes nothing."""
        take(found, {ADDRESS_03, ADDRESS_23})
        assert offered(machine) == (list(KEYS), '')
        monkeypatch.setattr(helper_process, 'is_left_running', lambda program: 'nvidia-smi' in program)
        monkeypatch.setattr(nvidia_smi, 'nvidia_smi_executable', lambda: 'nvidia-smi')
        take(None, {ADDRESS_03, ADDRESS_23})
        assert offered(machine) == (left, '' if left else unreal_memory.REASON)

    def test_a_reading_that_did_not_ask_changes_nothing(self, machine):
        """Windows: a card without a figure per process is offered as before."""
        for _ in range(5):
            take(reading(asked=False), {ADDRESS_03, ADDRESS_23})
        assert offered(machine) == (list(KEYS), '')

    def test_the_worker_page_names_the_card(self, machine):
        """UL-CARD-8: one plain warning per card, in the text length the manager takes."""
        unreal_memory.note(reading(KEYS[0]))
        inv = machine.inventory()
        [warning] = [entry for entry in card_warnings.build(inv, matching.evaluate(machine.section(), inv))
                     if entry['code'] == 'unreal_memory_unread']
        assert warning['key'] == KEYS[1] and len(warning['text']) <= card_warnings.MAX_TEXT
        assert warning['text'] == ("Unreal does not render on Card 1 (PCI 23:00.0): the worker cannot read how much of "
                                   "its memory a single program uses.")


class TestMeasuresProcess:

    @pytest.mark.parametrize('cards, expected', [({ADDRESS_03}, True), ({ADDRESS_23}, False),
                                                 ({ADDRESS_03, ADDRESS_23}, False)])
    def test_counts_the_cards_unreal_may_use(self, cards, expected):
        """UL-MEM-1: an unread card that is not used for Unreal does not spoil the figure."""
        assert take(reading(KEYS[0]), cards).measures_process is expected

    @pytest.mark.parametrize('cards, expected', [({ADDRESS_03}, True), ({ADDRESS_03, ADDRESS_23}, False)])
    def test_the_overflow_mark_counts_them_too(self, cards, expected):
        """UL-MEM-2: an NVIDIA card beside the AMD card in use does not make its overflow unknown."""
        assert take(reading(*KEYS, outside=KEYS[:1]), cards).measures_shared is expected

    def test_a_reading_that_did_not_ask_keeps_its_own_answer(self):
        assert take(reading(KEYS[0], asked=False), {ADDRESS_03}).measures_process is False


class TestRunningJob:

    @pytest.fixture
    def cached_probe(self, machine):
        """The sampler decides its cards from the cached probe."""
        vram.reset_for_tests()
        cards_cache.reset_for_tests()
        cards_cache._cache = (0.0, (None, None), SimpleNamespace(inventory=machine.inventory()))
        yield
        cards_cache.reset_for_tests()
        vram.reset_for_tests()

    def test_a_listing_that_fails_half_way_keeps_the_job_measured(self, machine, cached_probe):
        """UL-CARD-8: the card is no longer offered, but its late peak still decides the memory test."""
        trace = VramTrace(spill=spill.SpillWatch(reference_mb=None, used_at_gate_mb=500, margin_mb=256))
        for second in range(1, 64):
            found = reading(*(KEYS if second == 1 else ()), used=15500 if second == 63 else 9000)
            whole = vram.take_reading(0, clock=lambda: float(second), read=lambda pids: found,
                                      cards=lambda: vram.unreal_card_set(clock=lambda: float(second)))
            trace.add(vram.only_card(whole, KEYS[0]), frozenset({7}))
        assert offered(machine) == ([], unreal_memory.REASON)
        run = phase_run('render', {0: 500}, {0: 500}, trace)
        assert trace.samples == 63 and pilot.measure([run], None).verdict == 'does_not_fit'
        [text] = spill.card_full_warnings([run])
        assert '15500 of 16384 MB' in text


class TestHeartbeat:

    @pytest.fixture
    def payload(self, monkeypatch):
        """The heartbeat's ``gpu_memory`` for one sample."""
        monkeypatch.setattr(config_unreal, 'ENABLED', True)
        monkeypatch.setattr(runtime, 'startup', lambda: None)

        def of(found):
            unreal_memory.note(found)
            monkeypatch.setattr(runtime, 'sampler', lambda: SimpleNamespace(latest=lambda: found))
            return capabilities.gpu_memory_payload()

        return of

    def test_an_unread_card_is_left_out(self, payload):
        """UL-CARD-8: the manager plans nothing for it; with no other card there is no ``gpu_memory``."""
        found = payload(reading(KEYS[1]))
        assert [gpu['card_key'] for gpu in found['gpus']] == [KEYS[1]] and found['capabilities']['process'] is True
        unreal_memory.reset_for_tests()
        assert payload(reading()) is None

    def test_the_card_of_a_running_claim_stays_until_the_claim_ends(self, machine, payload):
        """UL-CARD-8: without it the manager refuses the finished memory test of a card it no longer knows."""
        adapter_choice.reset_for_tests()
        adapter_choice.choose(9, key=KEYS[0], claim_id='a' * 32)
        try:
            assert [gpu['card_key'] for gpu in payload(reading(KEYS[1]))['gpus']] == list(KEYS)
            assert offered(machine)[0] == [KEYS[1]]    # still not offered to another job
            adapter_choice.forget('a' * 32)
            assert [gpu['card_key'] for gpu in payload(reading(KEYS[1]))['gpus']] == [KEYS[1]]
        finally:
            adapter_choice.reset_for_tests()

    def test_a_held_card_is_matched_by_address(self):
        unreal_memory.note(reading())
        kept = vram.without_unread(reading(), keep=['pci:00000000:03:00.0', 'not-a-key'])
        assert [gpu.card_key for gpu in kept.gpus] == [KEYS[0]]

    def test_one_failed_sample_or_a_reading_that_did_not_ask_changes_nothing(self, payload):
        payload(reading(*KEYS))
        for found in (reading(at=2.0), reading(asked=False)):
            assert [gpu['card_key'] for gpu in payload(found)['gpus']] == list(KEYS)
