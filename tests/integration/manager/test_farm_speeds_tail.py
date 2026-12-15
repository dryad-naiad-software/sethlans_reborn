# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the farm figures the tail rule reads (TL-3, BM-12, BM-17).

``farm_speeds`` over ``available_q | Q(worker=poller)`` with real workers and rows.
"""

import pytest
from django.db.models import Q
from django.utils import timezone

from workers.models import Worker
from workers.services.farm_speeds import farm_speeds
from workers.worker_states import available_q

from tests.unit.manager.card_report_helpers import KEY, KEY_2, card
from .benchmark_helpers import _open_benchmark_gate, seed  # noqa: F401
from .tail_rule_helpers import worker

pytestmark = pytest.mark.django_db


def _speeds(poller):
    return farm_speeds(available_q(timezone.now(), 'worker__') | Q(worker=poller))


@pytest.fixture
def poller_and_peer(make_worker_client):
    """A poller whose stored hold is ``in_use`` (3 s) and an available peer (2 s)."""
    poller, _client = worker(make_worker_client, 'poller', 3.0, hold='in_use')
    peer, _client = worker(make_worker_client, 'peer', 2.0)
    return poller, peer


def test_the_poller_counts_whatever_its_hold(poller_and_peer):
    """TL-3: a polling worker's own figures are read though its stored hold is set."""
    poller, peer = poller_and_peer

    speeds = _speeds(poller)

    assert speeds['devices'] == {poller.pk: {KEY: 3.0}, peer.pk: {KEY: 2.0}}
    assert speeds['fastest'] == {'gpu': 2.0}


@pytest.mark.parametrize('case', ['offline', 'paused', 'outside_hours', 'in_use', 'pending', 'disabled'])
def test_workers_that_cannot_render_neither_count_nor_set_the_fastest(make_worker_client, poller_and_peer, case):
    """TL-3: offline, held, pending and disabled workers are left out, so a fast one of them sets no ``fastest``."""
    poller, peer = poller_and_peer
    other, _client = worker(make_worker_client, 'other', 1.0, online=case != 'offline',
                            hold=case if case in ('paused', 'outside_hours', 'in_use') else None)
    Worker.objects.filter(pk=other.pk).update(
        approval='pending' if case == 'pending' else 'accepted',
        disabled_at=timezone.now() if case == 'disabled' else None)

    speeds = _speeds(poller)

    assert set(speeds['devices']) == {poller.pk, peer.pk}
    assert speeds['fastest'] == {'gpu': 2.0}


def test_an_unticked_card_does_not_count(make_worker_client):
    """TL-3, BM-17: a row of a card that is not ticked is no current figure."""
    poller, _client = worker(make_worker_client, 'poller', 3.0, cards=[card(), card(key=KEY_2, ticked=False)])
    seed(poller, KEY_2, seconds=0.5)

    speeds = _speeds(poller)

    assert speeds['devices'][poller.pk] == {KEY: 3.0}
    assert [entry[1] for entry in speeds['entries']] == [KEY] and speeds['fastest'] == {'gpu': 3.0}


def test_rows_of_different_blender_versions_count_alike(make_worker_client):
    """BM-17, TL-3: the farm's figures are compared whatever Blender version measured them."""
    old, _client = worker(make_worker_client, 'old', None)
    new, _client = worker(make_worker_client, 'new', None)
    seed(old, KEY, seconds=4.0, blender_version='4.2.19')
    seed(new, KEY, seconds=2.5, blender_version='5.0.1')

    assert _speeds(old)['fastest'] == {'gpu': 2.5}


def test_a_combined_slot_is_one_entry_and_a_cpu_row_is_the_cpu_class(make_worker_client):
    """TL-3, BM-12: combined mode has one slot of ``1 / sum(1 / s_i)``; ``cpu`` is its own class."""
    both = [card(), card(key=KEY_2)]
    combined, _client = worker(make_worker_client, 'combined', 2.0, cards=both, method='cpu_gpu')
    seed(combined, KEY_2, seconds=4.0)
    seed(combined, 'cpu', seconds=40.0)
    Worker.objects.filter(pk=combined.pk).update(card_status={**combined.card_status, 'gpu_mode': 'combined'})

    speeds = _speeds(combined)
    entries = speeds['entries']

    assert sorted((key, kind) for _pk, key, kind, _seconds in entries) == [
        ('cpu', 'cpu'), (f'{KEY}+{KEY_2}', 'gpu')]
    assert {key: seconds for _pk, key, _kind, seconds in entries}[f'{KEY}+{KEY_2}'] == pytest.approx(4 / 3)
    assert speeds['slot_fastest'] == {'cpu': 40.0, 'gpu': pytest.approx(4 / 3)}


def test_a_combined_slot_with_a_card_without_a_row_is_unknown(make_worker_client):
    """BM-12: one card with no current row makes the slot's figure unknown, so it has no entry."""
    combined, _client = worker(make_worker_client, 'combined', 2.0, cards=[card(), card(key=KEY_2)])
    Worker.objects.filter(pk=combined.pk).update(card_status={**combined.card_status, 'gpu_mode': 'combined'})

    speeds = _speeds(combined)

    assert speeds['entries'] == [] and speeds['slot_fastest'] == {}


def test_split_mode_has_one_entry_per_card(make_worker_client):
    """TL-3: split mode lists each card with a current row on its own."""
    split, _client = worker(make_worker_client, 'split', 2.0, cards=[card(), card(key=KEY_2)])
    seed(split, KEY_2, seconds=4.0)
    entries = _speeds(split)['entries']

    assert sorted((key, seconds) for _pk, key, _kind, seconds in entries) == [(KEY, 2.0), (KEY_2, 4.0)]
