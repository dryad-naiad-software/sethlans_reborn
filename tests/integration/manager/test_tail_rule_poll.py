# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the tail rule through the worker poll view (TL-1..TL-6, AC-11).

Real poll view, real benchmark rows and workers; only the clock is the real one (ages are set on the
rows).  Two fast workers (2 s) and a slow poller (6 s) unless a test says otherwise; the last two jobs of
a group are queued behind one finished job.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from workers.models import Worker

from tests.unit.manager.card_report_helpers import KEY, KEY_2, card
from .benchmark_helpers import _open_benchmark_gate, seed  # noqa: F401
from .tail_rule_helpers import FAST, JOBS, POLL, SLOW, group, offered, worker

pytestmark = pytest.mark.django_db


@pytest.fixture
def farm(make_worker_client):
    """Two fast workers and a slow poller; returns the poller's ``(worker, client)``."""
    worker(make_worker_client, 'fast-a', FAST)
    worker(make_worker_client, 'fast-b', FAST)
    return worker(make_worker_client, 'poller', SLOW)


@pytest.mark.parametrize('kind', ['animation', 'tiled'])
def test_a_slow_poller_is_not_offered_the_last_jobs_of_a_group(farm, project, asset, kind):
    """AC-11, TL-1, TL-4: two unfinished jobs, two fast devices, a 3x slower poller: both held; a fast one gets them."""
    _poller, client = farm
    jobs = group(project, asset, kind)

    assert offered(client) & {job.pk for job in jobs} == set()
    assert {job.pk for job in jobs} <= offered(client, free_devices=None)


@pytest.mark.parametrize(('age', 'avg_done', 'held'), [
    (60, 100, True), (601, 100, False),   # the 600 s floor
    (700, 400, True), (801, 400, False),  # 2 x the average DONE time wins over the floor
], ids=['recent', 'past_floor', 'inside_double_average', 'past_double_average'])
def test_the_hold_ends_after_the_window_without_a_start(farm, project, asset, age, avg_done, held):
    """AC-11, TL-4: the hold lasts max(600 s, 2 x average DONE render time) after the group's last start."""
    _poller, client = farm
    jobs = {job.pk for job in group(project, asset, 'animation', last_start_age=age, avg_done=avg_done)}

    assert (offered(client) & jobs == set()) is held


@pytest.mark.parametrize(('age', 'held'), [(60, True), (601, False)], ids=['recent', 'past_window'])
def test_a_group_with_no_start_is_held_from_when_it_was_queued(farm, project, asset, age, held):
    """TL-4: with no job started yet the window runs from the first queued time."""
    _poller, client = farm
    jobs = {job.pk for job in group(project, asset, 'animation', started=False, last_start_age=age)}

    assert (offered(client) & jobs == set()) is held


def test_a_combined_slot_of_a_fast_worker_makes_a_split_card_slow(make_worker_client, project, asset):
    """TL-3: two 100 s cards in combined mode are a 50 s slot, so a 150 s split card is slow (not against 100 s)."""
    fast, _client = worker(make_worker_client, 'combined', 100.0, cards=[card(), card(key=KEY_2)])
    _poller, client = worker(make_worker_client, 'poller', 150.0)
    seed(fast, KEY_2, seconds=100.0)
    Worker.objects.filter(pk=fast.pk).update(card_status={**fast.card_status, 'gpu_mode': 'combined'})
    jobs = {job.pk for job in group(project, asset, 'animation', queued=1)}

    assert offered(client) & jobs == set()


@pytest.mark.parametrize('hold', ['paused', 'outside_hours', 'in_use', 'offline'])
def test_fast_workers_that_cannot_render_do_not_hold_the_tail(make_worker_client, project, asset, hold):
    """AC-11, TL-3: paused, outside-hours, in-use and offline fast workers are no fast devices; the poller gets the jobs."""
    for name in ('fast-a', 'fast-b'):
        worker(make_worker_client, name, FAST, hold=None if hold == 'offline' else hold, online=hold != 'offline')
    _poller, client = worker(make_worker_client, 'poller', SLOW)
    jobs = {job.pk for job in group(project, asset, 'animation')}

    assert jobs <= offered(client)


def test_one_available_fast_device_does_not_hold_a_two_job_tail(make_worker_client, project, asset):
    """TL-3, TL-4: with one fast worker held the fast count is 1, below the two unfinished jobs, so they are offered."""
    worker(make_worker_client, 'fast-a', FAST)
    worker(make_worker_client, 'fast-b', FAST, hold='paused')
    _poller, client = worker(make_worker_client, 'poller', SLOW)
    two = {job.pk for job in group(project, asset, 'animation')}

    assert two <= offered(client)


def test_a_poller_with_an_in_use_hold_is_held_back_by_its_own_figure(make_worker_client, project, asset):
    """TL-2, TL-3: the poller's stored hold lags a heartbeat; its own figure is read anyway."""
    worker(make_worker_client, 'fast-a', FAST)
    worker(make_worker_client, 'fast-b', FAST)
    _poller, client = worker(make_worker_client, 'poller', SLOW, hold='in_use')
    jobs = {job.pk for job in group(project, asset, 'animation')}

    assert offered(client) & jobs == set()


def test_a_card_one_and_a_half_times_slower_gets_the_jobs(make_worker_client, project, asset):
    """TL-4: only a figure above 2.0 x fastest holds; 1.5x does not."""
    worker(make_worker_client, 'fast-a', FAST)
    worker(make_worker_client, 'fast-b', FAST)
    _poller, client = worker(make_worker_client, 'poller', 3.0)
    jobs = {job.pk for job in group(project, asset, 'animation')}

    assert jobs <= offered(client)


@pytest.mark.parametrize('case', ['eevee', 'no_free_devices', 'no_figure', 'standalone'])
def test_jobs_the_rule_does_not_cover_are_never_held(farm, project, asset, case):
    """TL-1, TL-2: Eevee, a poll without free_devices, a poll device with no figure, and standalone jobs are offered."""
    _poller, client = farm
    jobs = {job.pk for job in group(
        project, asset, 'standalone' if case == 'standalone' else 'animation',
        engine='BLENDER_EEVEE_NEXT' if case == 'eevee' else 'CYCLES')}
    free = {'no_free_devices': None, 'no_figure': KEY_2}.get(case, KEY)

    assert jobs <= offered(client, free_devices=free)


def test_only_the_job_kind_whose_poll_device_is_slow_is_held(make_worker_client, project, asset):
    """TL-2, TL-4: a slow card holds the GPU jobs; the poller's own fast cpu still gets the CPU jobs."""
    worker(make_worker_client, 'fast-a', FAST)
    worker(make_worker_client, 'fast-b', FAST)
    poller, client = worker(make_worker_client, 'poller', SLOW, method='cpu_gpu')
    seed(poller, 'cpu', seconds=40.0)
    gpu = {job.pk for job in group(project, asset, 'animation', render_device='GPU')}
    cpu = {job.pk for job in group(project, asset, 'tiled', render_device='CPU', label='Cpu')}

    got = offered(client, free_devices=f'{KEY},cpu')

    assert got & gpu == set() and cpu <= got


@pytest.mark.parametrize(('free', 'status'), [
    ('not-a-card', 400),
    (','.join([KEY] * 18), 400),
    ('cpu+' + KEY, 400),
    (','.join([KEY] * 17), 200),
], ids=['junk', 'eighteen', 'cpu_in_a_slot', 'seventeen'])
def test_a_bad_free_devices_is_refused(farm, project, asset, free, status):
    """TL-2: more than 17 entries, or an entry that is not cpu, a card key or card keys joined by +, is 400."""
    _poller, client = farm

    assert client.get(JOBS, {**POLL, 'free_devices': free}).status_code == status


@pytest.mark.parametrize('params', [{'status': 'QUEUED', 'assigned_worker__isnull': 'true'},
                                    {**POLL, 'renderers': 'UNREAL'}], ids=['no_versions', 'unreal_only'])
def test_a_bad_free_devices_is_refused_on_any_worker_poll(farm, params):
    """TL-2: the value is checked even when no Blender job would be asked for."""
    _poller, client = farm

    assert client.get(JOBS, {**params, 'free_devices': 'junk'}).status_code == 400


def _poll_queries(client, free_devices):
    with CaptureQueriesContext(connection) as captured:
        offered(client, free_devices)
    return len(captured)


def test_a_released_slow_poll_costs_the_farm_query_and_one_per_group_kind(farm, project, asset):
    """TL-6: a poll device with no figure adds the farm query; a slow one adds one grouped query per group kind."""
    _poller, client = farm
    group(project, asset, 'animation', last_start_age=9999)
    group(project, asset, 'tiled', last_start_age=9999, label='Old')
    _poll_queries(client, None)  # the first request of a client pays one-off queries
    base = _poll_queries(client, None)

    assert _poll_queries(client, KEY_2) == base + 1  # no figure: farm_speeds only
    assert _poll_queries(client, KEY) == base + 3  # farm_speeds, animation groups, tiled groups


def test_the_hold_costs_the_same_for_one_group_or_many(farm, project, asset):
    """TL-6: the grouped queries do not grow with the number of groups."""
    _poller, client = farm
    group(project, asset, 'animation')
    _poll_queries(client, KEY)  # warm-up, as above
    one_group = _poll_queries(client, KEY)

    for index in range(3):
        group(project, asset, 'tiled', label=f'More{index}')

    assert _poll_queries(client, KEY) == one_group
