# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Age eviction (Blender scenes SC-WK-6, AC-7; test 19): idle scenes older than ``MAX_AGE_DAYS`` go after
a job's report, never inside a scene scope; in-use and young ones stay; 0 is off; Unreal keeps it off.
"""
import pytest

from sethlans_worker_agent import job_lifecycle
from sethlans_worker_agent.project_archive import eviction, limits
from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.scene_cache import runtime
from sethlans_worker_agent.scene_cache.acquire import acquire

from ._world import BLEND, LocalFetch, asset, make_scene_cache, sha256, zip_bytes

DAY = 24 * 3600
OLD, YOUNG = zip_bytes(), BLEND


class _Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def _cache_with_two_scenes(tmp_path, max_age):
    clock = _Clock()
    sc = make_scene_cache(tmp_path, max_age=max_age, clock=clock)
    for data, kind, blend in ((OLD, 'zip', 'shot/main.blend'), (YOUNG, 'blend', '')):
        with acquire(asset(data, kind, blend), 1, Abort(), scene_cache=sc, fetch_factory=LocalFetch(data)):
            pass
        clock.now += DAY  # OLD was last used a day before YOUNG
    clock.now += DAY  # OLD: 3 days idle, YOUNG: 2 days
    return sc


@pytest.mark.parametrize('max_age_days, gone', [(2.5, {sha256(OLD)}), (1, {sha256(OLD), sha256(YOUNG)}), (0, set())])
def test_idle_entries_older_than_the_limit_go(tmp_path, max_age_days, gone):
    sc = _cache_with_two_scenes(tmp_path, int(max_age_days * DAY))
    before = set(sc.archive.ready_shas())

    eviction.evict_older_than(sc.archive, sc.archive.limits.max_age_seconds)

    assert set(sc.archive.ready_shas()) == before - gone
    assert all(not sc.archive.entry_dir(pin).exists() for pin in gone)


def test_an_entry_in_use_stays(tmp_path):
    sc = _cache_with_two_scenes(tmp_path, DAY)
    assert sc.archive.acquire(sha256(OLD), touch=False)
    try:
        eviction.evict_older_than(sc.archive, DAY)
        assert sc.archive.state(sha256(OLD)) == 'ready'
    finally:
        sc.archive.release(sha256(OLD))


def test_unreal_limits_keep_it_off():
    assert limits.from_config().cache.max_age_seconds == 0


def test_it_runs_after_the_report_outside_the_scope(mocker, tmp_path):
    """SC-WK-6: the job lifecycle evicts after the result report, once the executor (and its scope) ended."""
    sc = _cache_with_two_scenes(tmp_path, DAY)
    runtime.install_for_tests(sc)
    order = []
    mocker.patch.object(job_lifecycle, '_execute_and_release', side_effect=lambda *a: order.append('execute'))
    mocker.patch.object(job_lifecycle, '_report_result',
                        side_effect=lambda *a: order.append(('report', len(sc.archive.ready_shas()))))
    mocker.patch('sethlans_worker_agent.job_processor.get_worker_capacity', return_value=None)

    job_lifecycle._process_claimed_job_inner({'id': 19})

    assert order == ['execute', ('report', 2)] and sc.archive.ready_shas() == []
