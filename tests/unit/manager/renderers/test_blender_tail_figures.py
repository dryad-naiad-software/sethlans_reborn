# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests: the tail rule's figures, with no database (TL-2, TL-3, TL-4, BM-12).

``combined_figure``, ``poll_device``, ``own_figure`` and ``slow_devices`` on plain dicts.
"""

from types import SimpleNamespace

import pytest

from workers.renderers.blender_tail import own_figure, poll_device, slow_devices
from workers.services.farm_speeds import combined_figure

A, B, C = 'pci:0000:01:00.0', 'pci:0000:02:00.0', 'pci:0000:03:00.0'
POLLER = SimpleNamespace(pk=1)


def test_the_combined_figure_is_the_reciprocal_of_the_summed_reciprocals():
    """BM-12: two cards of 2 s and 4 s make a slot of 4/3 s."""
    assert combined_figure({A: 2.0, B: 4.0}, [A, B]) == pytest.approx(4 / 3)


@pytest.mark.parametrize('figures', [{A: 2.0}, {A: 2.0, B: None}, {A: 2.0, B: 0}, {}],
                         ids=['missing', 'none', 'zero', 'empty'])
def test_the_combined_figure_is_unknown_when_a_card_has_no_figure(figures):
    """BM-12: one card without a current row makes the whole slot unknown."""
    assert combined_figure(figures, [A, B]) is None


@pytest.mark.parametrize(('render_device', 'free', 'expected'), [
    ('GPU', [A, 'cpu'], A), ('GPU', ['cpu', A], A), ('GPU', ['cpu'], None),
    ('CPU', [A, 'cpu'], 'cpu'), ('CPU', [A], None),
    ('ANY', [B, 'cpu'], B), ('ANY', ['cpu', B], 'cpu'), ('ANY', [], None),
])
def test_the_poll_device_is_the_first_entry_the_job_can_use(render_device, free, expected):
    """TL-2: GPU takes a card entry, CPU takes ``cpu``, ANY takes the first entry."""
    assert poll_device(render_device, free) == expected


def test_a_slot_entry_reads_its_combined_figure():
    """TL-2, BM-12: a ``+`` entry is the combined figure of its cards; a plain entry its own row."""
    figures = {A: 2.0, B: 2.0}

    assert own_figure(f'{A}+{B}', figures) == pytest.approx(1.0)
    assert own_figure(A, figures) == 2.0
    assert own_figure(C, figures) is None


def _speeds(own, fast_gpu=2.0, fast_cpu=40.0, gpu_devices=2, cpu_devices=1):
    """The input of ``slow_devices``: the farm's entries, the poller's own, and ``slot_fastest`` over them (TL-3)."""
    entries = [(10 + n, A, 'gpu', fast_gpu) for n in range(gpu_devices)]
    entries += [(20 + n, 'cpu', 'cpu', fast_cpu) for n in range(cpu_devices)]
    entries += [(POLLER.pk, key, 'cpu' if key == 'cpu' else 'gpu', seconds) for key, seconds in own.items()]
    slot_fastest = {}
    for _pk, _key, kind, seconds in entries:
        slot_fastest[kind] = min(seconds, slot_fastest.get(kind, seconds))
    return {'slot_fastest': slot_fastest, 'devices': {POLLER.pk: own}, 'entries': entries}


@pytest.mark.parametrize(('own', 'free', 'expected'), [
    ({A: 6.0}, [A], {'GPU': 2, 'ANY': 3}),            # 3x slower: GPU and ANY held; ANY counts both classes
    ({A: 4.0}, [A], {}),                              # exactly 2x is not slower
    ({A: 3.0}, [A], {}),                              # 1.5x
    ({A: 2.0, 'cpu': 100.0}, ['cpu'], {'CPU': 1, 'ANY': 4}),  # CPU: its class; ANY: both (poller's own fast card counts)
    ({A: 6.0, 'cpu': 40.0}, [A, 'cpu'], {'GPU': 2, 'ANY': 4}),  # a fast cpu is not held by the card
    ({}, [A], {}),                                    # no figure
], ids=['gpu_slow', 'boundary', 'mild', 'cpu_slow', 'fast_cpu', 'no_figure'])
def test_the_slow_job_kinds_and_their_fast_device_count(own, free, expected):
    """TL-3, TL-4: a kind is slow when its poll device is above 2.0 x its class's fastest; the count is per class."""
    assert slow_devices(_speeds(own), POLLER, free) == expected


def test_a_poller_faster_than_the_farm_is_never_slow():
    """TL-3: the poller's own figure counts toward ``fastest``, so the fastest device is never held."""
    speeds = _speeds({A: 1.0}, fast_gpu=2.0)

    assert slow_devices(speeds, POLLER, [A]) == {}


def test_a_combined_slot_is_the_fastest_of_its_class():
    """TL-3: a combined slot of two 100 s cards is 50 s, so a 150 s card is slow though it is 1.5x the per-card 100 s."""
    speeds = {'slot_fastest': {'gpu': 50.0}, 'devices': {POLLER.pk: {A: 150.0}},
              'entries': [(10, f'{B}+{C}', 'gpu', 50.0), (POLLER.pk, A, 'gpu', 150.0)]}

    assert slow_devices(speeds, POLLER, [A]) == {'GPU': 1, 'ANY': 1}
