# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The not-enough-disk messages of the scene cache and the Unreal project cache (issue #441).

Below the ``MIN_FREE_GB`` reserve every scene was refused with "0.0 GiB needed, 0.0 GiB free": the
scene's size lost to one decimal of GiB, and "free" was the disk's free space minus the reserve,
clamped at 0. The message now gives the scene's size in a unit that shows it, the disk's real free
space, and the reserve with the setting that sets it; no local path.
"""
import pytest

from sethlans_worker_agent.project_archive import disk_text, eviction
from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.project_archive.errors import InsufficientDiskError
from sethlans_worker_agent.scene_cache import SceneError
from sethlans_worker_agent.scene_cache.acquire import acquire, error_message

from ._world import BLEND, GIB, LocalFetch, asset, make_scene_cache

MIB = 1024 ** 2
FREE = int(14.8 * GIB)  # the disk's free space, below the 20 GiB reserve


def test_a_small_scene_below_the_reserve_names_its_size_the_free_space_and_the_setting(tmp_path):
    """#441: a 4 KiB scene on a disk with 14.8 GiB free and a 20 GiB reserve; the old text read 0.0 and 0.0."""
    sc = make_scene_cache(tmp_path, min_free=20 * GIB, free=FREE)

    with pytest.raises(SceneError) as caught:
        with acquire(asset(BLEND, 'blend'), 1, Abort(), scene_cache=sc, fetch_factory=LocalFetch(BLEND)):
            pass

    assert str(caught.value) == ("Not enough disk space for the scene: it needs 4.0 KiB; the disk has 14.8 GiB "
                                 "free and this worker keeps 20 GiB free ([scenes] MIN_FREE_GB).")
    assert str(tmp_path) not in str(caught.value)


@pytest.mark.parametrize('exc, expected', [
    (InsufficientDiskError(int(4.2 * MIB), free=FREE, min_free=20 * GIB),
     "Not enough disk space for the scene: it needs 4.2 MiB; the disk has 14.8 GiB free and this worker "
     "keeps 20 GiB free ([scenes] MIN_FREE_GB)."),
    (InsufficientDiskError(900, free=25 * GIB, min_free=20 * GIB, reserved=6 * GIB),
     "Not enough disk space for the scene: it needs 900 bytes; the disk has 25.0 GiB free (6.0 GiB of it set "
     "aside for other jobs) and this worker keeps 20 GiB free ([scenes] MIN_FREE_GB)."),
    (InsufficientDiskError(60 * GIB, free=500 * GIB, min_free=20 * GIB, budget=50 * GIB, cache_full=True),
     "Not enough room in the scene cache for the scene: it needs 60.0 GiB; the cache may hold 50 GiB "
     "([scenes] CACHE_MAX_GB)."),
    (InsufficientDiskError(3 * GIB, free=500 * GIB, min_free=20 * GIB, budget=50 * GIB, cache_used=int(48.5 * GIB),
                           cache_full=True),
     "Not enough room in the scene cache for the scene: it needs 3.0 GiB; the cache may hold 50 GiB "
     "([scenes] CACHE_MAX_GB) and what is already cached takes 48.5 GiB."),
], ids=['mib-scene-below-reserve', 'bytes-scene-other-jobs-reserved', 'cache-limit', 'cache-limit-with-entries'])
def test_scene_messages_carry_the_real_figures_and_name_the_scenes_settings(exc, expected):
    """#441: sizes below 1 GiB in MiB/KiB/bytes; free is the disk's own; the [scenes] setting is named."""
    message = error_message(exc)

    assert message == expected and 'Unreal' not in message


@pytest.mark.parametrize('exc, expected', [
    (InsufficientDiskError(int(4.2 * MIB), free=FREE, min_free=20 * GIB, budget=200 * GIB),
     "Insufficient local disk for Unreal project cache: it needs 4.2 MiB; the disk has 14.8 GiB free and this "
     "worker keeps 20 GiB free ([unreal] MIN_FREE_GB)."),
    (InsufficientDiskError(30 * GIB, free=900 * GIB, min_free=20 * GIB, budget=200 * GIB, cache_used=180 * GIB,
                           cache_full=True),
     "Not enough room in the Unreal project cache: it needs 30.0 GiB; the cache may hold 200 GiB "
     "([unreal] CACHE_MAX_GB) and what is already cached takes 180.0 GiB."),
], ids=['disk', 'cache-limit'])
def test_the_unreal_message_has_the_same_figures_and_names_the_unreal_settings(exc, expected):
    """#441: ``str()`` is the Unreal job's error; same content as the scene's, with the [unreal] settings."""
    assert str(exc) == expected


@pytest.mark.parametrize('size, expected', [
    (1023, '1.0 KiB'), (1024, '1.0 KiB'), (MIB - 1, '1.0 MiB'), (GIB - 1, '1.0 GiB'), (0, '0 bytes'),
], ids=['1023', '1024', 'mib-1', 'gib-1', 'zero'])
def test_sizes_round_into_the_next_unit_instead_of_reading_1024(size, expected):
    """#441: the unit is chosen after rounding, so a size just under a unit never reads "1024.0"."""
    assert disk_text.size_text(size) == expected


def test_the_error_keeps_need_available_and_budget():
    """#441: ``available`` stays what the disk could still give (free - reserved - min_free, never below 0)."""
    below = InsufficientDiskError(5, free=FREE, min_free=20 * GIB, reserved=GIB, budget=50 * GIB)
    above = InsufficientDiskError(5, free=30 * GIB, min_free=20 * GIB, reserved=GIB, budget=50 * GIB)

    assert (below.need, below.available, below.budget, below.free) == (5, 0, 50 * GIB, FREE)
    assert above.available == 9 * GIB


def test_a_failed_reservation_carries_the_last_read_figures(tmp_path):
    """#441: ``reserve`` raises with the disk's free bytes, the reserve and what other jobs hold."""
    archive = make_scene_cache(tmp_path, min_free=20 * GIB, free=25 * GIB, cache_max=50 * GIB).archive
    held = eviction.reserve(archive, 4 * GIB)
    try:
        with pytest.raises(InsufficientDiskError) as caught:
            eviction.reserve(archive, 2 * GIB)
    finally:
        held.release()

    exc = caught.value
    figures = (exc.need, exc.free, exc.min_free, exc.reserved, exc.cache_full)
    assert figures == (2 * GIB, 25 * GIB, 20 * GIB, 4 * GIB, False)


def test_a_populate_over_the_cache_limit_reports_the_limit_and_the_populate_size(tmp_path):
    """#441: a single-file publish reserves 0 disk bytes; the message names its size and CACHE_MAX, not the disk."""
    archive = make_scene_cache(tmp_path, cache_max=5 * GIB).archive

    with pytest.raises(InsufficientDiskError) as caught:
        eviction.reserve(archive, 0, populate_bytes=6 * GIB)

    assert caught.value.cache_full and caught.value.need == 6 * GIB and caught.value.budget == 5 * GIB
