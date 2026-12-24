# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One scope per job, from acquire to the end (Blender scenes SC-WK-3,
SC-WK-4, SC-WK-5).

``with acquire(asset, job_id, abort) as scene:`` (``abort`` combines the
job's stop event and the shutdown event):

1. The payload is checked (``payload.parse``).
2. ``populate.obtain_entry`` finds the scene in the cache, checked by
   ``verify_entry`` and the scene ``deep_check`` (``check.py``), or
   downloads it (``fetch.py``) and publishes it read-only: a ``.blend`` as
   ``tree/scene.blend``, a zip extracted with the safe extractor. A pin
   this process downloaded joins the ``rehashed`` set.
3. The job's work copy ``w/<key16>-j<job_id>/`` is built in tree mode
   (``working_tree``): hard links, with Blender's cache folders copied.
4. ``scene.blend_path`` is the work copy's ``.blend``.

On exit, whatever ended the scope (success, a failed render, a stop, an
exception), in order:

1. the job's own entry is stat-walked against the record captured at
   acquire; on a mismatch the entry is quarantined (WARNING) and
   ``scene.changed`` is set: the executor deletes the output and hands the
   job back with ``scene_changed``, never DONE;
2. the work copy is renamed into ``trash/`` and deleted, its links with the
   ignore-read-only delete that never clears the shared attribute;
3. the refcount is released.

When the worker shuts down and the job's output is thrown away
(``scene.abandoned``, issue #690) there is no time for that: step 1 is
skipped and step 2 only renames. The next start empties ``trash/`` and
``w/``, and every use of an entry checks it first (``populate.try_hit``).

A failure before the scope is entered raises ``SceneError`` whose text is
the job's ERROR message; a stop raises ``AbortedError`` (the stop path).
Error texts carry no local path (SC-WK-5): a cache failure gives a fixed
text or the exception's class name, and its full text is logged at
WARNING. A publish collision (``CacheKeyCollisionError``) raises
``SceneEntryBusy``, which the executor hands back instead of ERROR (C23-4).
"""
import logging
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from sethlans_worker_agent.project_archive import disk_text, eviction, populate, working_tree
from sethlans_worker_agent.project_archive.entry_record import stat_mismatches
from sethlans_worker_agent.project_archive.errors import (
    AbortedError, ArchiveChangedError, ArchiveError, ArchivePinMismatchError, CacheKeyCollisionError,
    CacheUnavailableError, InsufficientDiskError, ShareUnavailableError, UnsafeArchiveError,
)
from sethlans_worker_agent.project_archive.layout import key16
from sethlans_worker_agent.scene_cache import check, fetch, payload as scene_payload, runtime
from sethlans_worker_agent.scene_cache.errors import (
    BLEND_MISSING, PIN_MISMATCH, SceneDownloadError, SceneEntryBusy, SceneError,
)

logger = logging.getLogger(__name__)

UNAVAILABLE = "Scene cache unavailable: "
DISK_FULL = "Not enough disk space for the scene: "
DISK_FULL_CACHE = "Not enough room in the scene cache for the scene: "
CACHE_CHECK_FAILED = "a cache folder failed its owner or link check"
SCENE_CHANGED_IN_COPY = "Scene download failed: the scene changed while it was copied"


@dataclass
class SceneHandle:
    """What the job renders from.

    ``changed`` is set on exit when the entry changed during the job. The job sets ``abandoned`` when
    the worker shuts down and the output is thrown away.
    """
    blend_path: str
    work_root: Path
    sha256: str
    changed: bool = False
    abandoned: bool = False


def _own_text(exc: BaseException) -> Optional[str]:
    """Messages built only from the payload, the zip and fixed texts (no local path can be in them)."""
    if isinstance(exc, ArchivePinMismatchError):
        return PIN_MISMATCH
    if isinstance(exc, UnsafeArchiveError):
        return f"Unsafe scene zip: {exc.reason}" + (f" ({exc.entry})" if exc.entry else '')
    if isinstance(exc, InsufficientDiskError):  # #441: the disk's real free space and the [scenes] setting
        subject = DISK_FULL_CACHE if exc.cache_full else DISK_FULL
        return subject + disk_text.shortage_text(exc, 'scenes')
    if isinstance(exc, working_tree.ScenePathTooLongError):
        return str(exc)
    if isinstance(exc, (SceneDownloadError, ShareUnavailableError)):  # fetch.py's own texts
        return f"Scene download failed: {exc}"
    return None


def error_message(exc: BaseException) -> str:
    """The SC-WK-5 job error message for a scene failure: a fixed text or a class name, never a path.

    Where the cause's own text is dropped, it is logged here at WARNING.
    """
    text = _own_text(exc)
    if text is not None:
        return text
    logger.warning("Scene cache failure (%s): %s", type(exc).__name__, exc)
    if isinstance(exc, ArchiveChangedError):
        return SCENE_CHANGED_IN_COPY
    if isinstance(exc, CacheUnavailableError):
        return UNAVAILABLE + CACHE_CHECK_FAILED
    if isinstance(exc, ArchiveError):
        return UNAVAILABLE + type(exc).__name__
    return UNAVAILABLE + (getattr(exc, 'strerror', None) or type(exc).__name__)


def _obtain(scene_cache, scene: scene_payload.ScenePayload, abort, fetch_factory) -> populate.AcquiredEntry:
    try:
        entry = populate.obtain_entry(
            scene_cache.archive, scene.sha256, fetch_factory(scene_cache, scene), abort,
            scene_cache.max_uncompressed, deep_check=check.scene_check(scene_cache, scene.kind),
            single_file=scene.single_file, read_only=True)
    except AbortedError:
        raise
    except CacheKeyCollisionError as exc:  # C23-4: a hand-back, not an ERROR
        logger.warning("Scene %s cannot be cached right now (%s); the job is handed back.",
                       key16(scene.sha256), exc)
        raise SceneEntryBusy() from exc
    except (ArchiveError, SceneDownloadError, ShareUnavailableError, OSError) as exc:
        raise SceneError(error_message(exc)) from exc
    if not entry.hit:
        scene_cache.mark_rehashed(scene.sha256)  # hashed in full at download
    return entry


def _materialize(scene_cache, entry, job_id, abort, link) -> working_tree.WorkTree:
    archive = scene_cache.archive
    try:
        archive.layout.check_child('w')
        return working_tree.materialize_tree(
            archive.layout, entry.tree, sha256=entry.sha256, job_id=job_id, mode=scene_cache.mode(),
            reserve=lambda n: eviction.reserve(archive, n), abort=abort, link=link)
    except AbortedError:
        raise
    except (ArchiveError, OSError) as exc:
        raise SceneError(error_message(exc)) from exc


def _blend_path(entry, work: working_tree.WorkTree, scene: scene_payload.ScenePayload) -> str:
    if scene.blend_path not in {item.relpath for item in entry.record.files}:  # exact name, any file system
        raise SceneError(BLEND_MISSING)
    return str(work.root.joinpath(*scene.blend_path.split('/')))


def _finish(scene_cache, entry, work: Optional[working_tree.WorkTree], handle: Optional[SceneHandle],
            job_id) -> None:
    """Check the entry, remove the work copy, release the refcount (SC-WK-4; quickly when abandoned)."""
    archive = scene_cache.archive
    abandoned = handle is not None and handle.abandoned
    remove = working_tree.set_aside if abandoned else working_tree.remove_tree_copy
    try:
        if handle is not None and not abandoned:
            bad = stat_mismatches(entry.entry_dir, entry.record)
            if bad:
                logger.warning("Scene %s changed during job %s: %d files differ; the job is handed back.",
                               key16(entry.sha256), job_id, len(bad))
                archive.quarantine(entry.sha256, f"post-job stat walk found {len(bad)} mismatching files")
                handle.changed = True
        if work is not None and not remove(work, archive.layout):
            logger.warning("Scene work copy %s could not be removed; recovery removes it at the next start.",
                           work.root.name)
    finally:
        archive.release(entry.sha256)


@contextmanager
def acquire(asset, job_id, abort, *, scene_cache=None, fetch_factory=fetch.make_fetch, link=os.link):
    """The job's scene scope; see the module docstring."""
    scene_cache = scene_cache if scene_cache is not None else runtime.current()
    scene = scene_payload.parse(asset)
    entry = _obtain(scene_cache, scene, abort, fetch_factory)
    work = handle = None
    try:
        work = _materialize(scene_cache, entry, job_id, abort, link)
        handle = SceneHandle(blend_path=_blend_path(entry, work, scene), work_root=work.root, sha256=entry.sha256)
        yield handle
    finally:
        _finish(scene_cache, entry, work, handle, job_id)
