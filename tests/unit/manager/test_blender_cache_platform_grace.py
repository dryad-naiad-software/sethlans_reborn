# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The manager's Blender cache keeps a dropped platform's builds for 24 hours (#326).

``wanted.reconcile`` with the model managers mocked (no database) and an injected clock.
"""
from datetime import datetime, timedelta, timezone as dt_timezone

import pytest

from workers.models import BlenderBuild
from workers.services.blender_cache import wanted

T0 = datetime(2026, 12, 21, 12, 0, tzinfo=dt_timezone.utc)
GRACE = wanted.PLATFORM_GRACE


@pytest.fixture
def cache(mocker):
    """Mocked rows and reported platforms; ``cache.platforms`` and ``cache.rows`` are set by the test."""
    state = mocker.Mock(platforms=set(), rows=set(), deleted=[])
    mocker.patch.object(wanted, 'wanted_versions', return_value={'4.5.9'})
    mocker.patch.object(wanted, 'wanted_platforms', side_effect=lambda: state.platforms)
    objects = mocker.patch.object(BlenderBuild, 'objects')
    objects.values_list.side_effect = lambda *a: set(state.rows)

    def delete(version, platform):
        state.deleted.append((version, platform))
        return (1, {})
    objects.filter.side_effect = lambda version, platform: mocker.Mock(delete=lambda: delete(version, platform))
    state.created = objects.bulk_create
    return state


def test_grace_is_24_hours():
    """#326: the grace period is 24 hours."""
    assert GRACE == timedelta(hours=24)


def test_a_dropped_platform_keeps_its_builds_until_24_hours_have_passed(cache):
    """#326: windows-arm64 is reported, then dropped: the periodic reconcile keeps its row for 24 h, then removes it."""
    cache.platforms = {'linux-x64', 'windows-arm64'}
    cache.rows = {('4.5.9', 'linux-x64'), ('4.5.9', 'windows-arm64')}
    wanted.reconcile(prune_platforms=True, now=T0)

    cache.platforms = {'linux-x64'}
    assert wanted.reconcile(prune_platforms=True, now=T0 + GRACE - timedelta(seconds=1)) == (0, 0)
    assert cache.deleted == []

    assert wanted.reconcile(prune_platforms=True, now=T0 + GRACE) == (0, 1)
    assert cache.deleted == [('4.5.9', 'windows-arm64')]


def test_a_registration_reconcile_removes_nothing_even_after_the_grace(cache):
    """#326: only the periodic reconcile (prune_platforms) removes a dropped platform's rows."""
    cache.platforms = {'linux-x64', 'macos-arm64'}
    cache.rows = {('4.5.9', 'linux-x64'), ('4.5.9', 'macos-arm64')}
    wanted.reconcile(now=T0)
    cache.platforms = {'linux-x64'}

    assert wanted.reconcile(now=T0 + 3 * GRACE) == (0, 0)
    assert cache.deleted == []


def test_a_new_platform_adds_builds_at_once(cache):
    """#326: a newly reported platform gets its QUEUED rows in the same reconcile."""
    cache.platforms = {'linux-x64', 'macos-arm64'}
    cache.rows = {('4.5.9', 'linux-x64')}

    assert wanted.reconcile(now=T0) == (1, 0)
    (rows,), _kwargs = cache.created.call_args
    assert [(r.version, r.platform) for r in rows] == [('4.5.9', 'macos-arm64')]


def test_a_platform_flipping_back_within_the_grace_fetches_nothing(cache):
    """#326: windows-arm64 dropped and reported again an hour later: no row is removed or queued again."""
    cache.platforms = {'windows-arm64'}
    cache.rows = {('4.5.9', 'windows-arm64')}
    wanted.reconcile(prune_platforms=True, now=T0)
    cache.platforms = {'macos-arm64'}
    cache.rows |= {('4.5.9', 'macos-arm64')}

    assert wanted.reconcile(prune_platforms=True, now=T0 + timedelta(minutes=10)) == (0, 0)
    cache.platforms = {'windows-arm64'}
    assert wanted.reconcile(prune_platforms=True, now=T0 + timedelta(hours=1)) == (0, 0)
    assert cache.deleted == []


def test_the_grace_starts_again_when_the_platform_is_reported_again(cache):
    """#326: a platform reported again restarts its 24 h count."""
    cache.platforms = {'windows-arm64'}
    cache.rows = {('4.5.9', 'windows-arm64')}
    wanted.reconcile(prune_platforms=True, now=T0)
    wanted.reconcile(prune_platforms=True, now=T0 + GRACE)  # still reported at 24 h
    cache.platforms = set()

    assert wanted.reconcile(prune_platforms=True, now=T0 + GRACE + timedelta(hours=23)) == (0, 0)
    assert wanted.reconcile(prune_platforms=True, now=T0 + 2 * GRACE) == (0, 1)


def test_rows_found_at_the_first_look_get_a_full_grace_period(cache):
    """#326: after a manager restart (nothing remembered) a platform nobody reports waits 24 h first."""
    cache.platforms = set()
    cache.rows = {('4.5.9', 'windows-arm64')}

    assert wanted.reconcile(prune_platforms=True, now=T0) == (0, 0)
    assert wanted.reconcile(prune_platforms=True, now=T0 + GRACE) == (0, 1)


def test_a_version_no_longer_supported_is_removed_at_once(cache):
    """#326 leaves version changes alone: 4.5.8 of a still-reported platform goes in any reconcile."""
    cache.platforms = {'linux-x64'}
    cache.rows = {('4.5.8', 'linux-x64'), ('4.5.9', 'linux-x64')}

    assert wanted.reconcile(now=T0) == (0, 1)
    assert cache.deleted == [('4.5.8', 'linux-x64')]


def test_a_reconcile_without_pruning_after_the_grace_does_not_restart_it(cache):
    """#326: a request thread's reconcile after the 24 h must not make the runner see the platform as new."""
    cache.platforms = {'windows-arm64'}
    cache.rows = {('4.5.9', 'windows-arm64')}
    wanted.reconcile(prune_platforms=True, now=T0)
    cache.platforms = set()

    assert wanted.reconcile(now=T0 + GRACE + timedelta(minutes=1)) == (0, 0)
    assert wanted.reconcile(prune_platforms=True, now=T0 + GRACE + timedelta(minutes=2)) == (0, 1)


def test_an_unsupported_version_of_a_kept_platform_is_removed_at_once(cache):
    """#326: the grace covers supported versions only; 4.5.8 of a platform in its grace goes in any reconcile."""
    cache.platforms = {'windows-arm64'}
    cache.rows = {('4.5.8', 'windows-arm64'), ('4.5.9', 'windows-arm64')}
    wanted.reconcile(now=T0)
    cache.rows = {('4.5.8', 'windows-arm64'), ('4.5.9', 'windows-arm64')}
    cache.deleted.clear()
    cache.platforms = set()

    assert wanted.reconcile(now=T0 + timedelta(hours=1)) == (0, 1)
    assert cache.deleted == [('4.5.8', 'windows-arm64')]
