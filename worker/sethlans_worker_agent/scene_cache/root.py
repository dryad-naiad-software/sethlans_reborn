# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene cache root, ``<worker data>/scenes/`` (Blender scenes SC-WK-1,
SC-WK-8), laid out with ``CacheLayout``.

``open_scene_cache(settings)`` does, in order:

1. ``prepare_root``: the root must not contain, or lie inside, Unreal's
   ``CACHE_DIR`` ("the scene cache and the Unreal cache folders must not
   contain each other"). A new root is created owner-only **from birth**;
   an existing one must be owned by the worker's user and must not be a
   reparse point. Its owner-only ACL is verified (re-applied once, which
   makes its content untrusted). Content is trusted only for a new root or
   one with the ``.acl-applied`` marker whose ACL verified as is.
2. The root's own owner lock (``owner_lock.acquire_for_process(root)``).
3. ``complete_root`` under that lock: link, owner and ACL again, the marker
   for a new root, a stale marker removed from an untrusted one, a write
   test.
4. The start-up clean (SC-WK-8), only now that the lock is held (on each
   try that gets this far; no Blender job runs before the cache opens):
   the old ``assets/`` folder and every file in ``temp/`` are deleted
   without following a link.
5. ``recovery.recover`` with ``keep_job_logs=0`` and no orphan sweep.
6. ``fs_unlink.link_delete_works`` on ``trash/``: when the ignore-read-only
   delete of a hard link fails, whole work copies are copied (one WARNING).
7. Age eviction at start (SC-WK-6).

Any failure raises ``SceneCacheUnavailable`` with the reason.
"""
import logging
import os
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Set

from sethlans_worker_agent.project_archive import eviction, fs_safe, fs_unlink, owner_lock, recovery
from sethlans_worker_agent.project_archive.cache import ArchiveCache, CacheLimits
from sethlans_worker_agent.project_archive.cache_root import (
    ACL_MARKER, ACL_REASON, CacheDirError, PreparedCacheDir,
)
from sethlans_worker_agent.scene_cache.errors import SceneCacheUnavailable
from shared import owner_only_acl
from shared.archive_rules.limits import SCENE_MAX_UNCOMPRESSED

logger = logging.getLogger(__name__)

CACHE_NAME = 'Scene cache'
ENTRY_LABEL = 'Scene cache entry'
NESTED_REASON = "the scene cache and the Unreal cache folders must not contain each other"
OWNER_REASON = "the scene cache folder is owned by another account"
LINK_REASON = "the scene cache folder is a symlink or junction"
COPY_MODE_WARNING = ("Deleting a read-only hard link is not supported here (%s); scene work copies are "
                     "copied, not linked.")


@dataclass(frozen=True)
class StartSettings:
    root: Path
    unreal_dir: str
    assets_dir: Path
    temp_dir: Path
    limits: CacheLimits
    stall_seconds: float


@dataclass
class SceneCache:
    """The usable scene cache: the archive cache plus this process's ``rehashed`` set and work mode."""
    archive: ArchiveCache
    stall_seconds: float
    max_uncompressed: int = SCENE_MAX_UNCOMPRESSED
    work_mode: str = 'hardlink'
    _rehashed: Set[str] = field(default_factory=set)
    _lock: threading.Lock = field(default_factory=threading.Lock)  # leaf: rehashed and work_mode

    def is_rehashed(self, pin: str) -> bool:
        with self._lock:
            return pin in self._rehashed

    def mark_rehashed(self, pin: str) -> None:
        with self._lock:
            self._rehashed.add(pin)

    def mode(self) -> str:
        with self._lock:
            return self.work_mode

    def use_copy_mode(self, reason: str) -> None:
        """Copy whole work copies from now on; WARNING once per process."""
        with self._lock:
            switched, self.work_mode = self.work_mode != 'copy', 'copy'
        if switched:
            logger.warning(COPY_MODE_WARNING, reason)


def _real(path) -> str:
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def check_not_nested(root: Path, unreal_dir: str) -> None:
    """Refuse a root equal to, inside, or containing Unreal's ``CACHE_DIR`` (SC-WK-1)."""
    if not unreal_dir:
        return
    a, b = _real(root), _real(unreal_dir)
    try:
        common = os.path.commonpath([a, b])
    except ValueError:  # different drives
        return
    if common in (a, b):
        raise CacheDirError(NESTED_REASON)


def _ensure_owner_only(path: Path):
    """``(ok, reapplied)``: verify the owner-only ACL, re-applying it once if needed."""
    if owner_only_acl.verify_owner_only(path):
        return True, False
    try:
        owner_only_acl.apply_owner_only(path)
    except (OSError, ValueError) as exc:
        logger.error("Could not apply the owner-only ACL to %s: %s", path, exc)
        return False, True
    return owner_only_acl.verify_owner_only(path), True


def _check_existing(path: Path) -> bool:
    """An existing root: not a link, owned by this user. Returns whether it carries the marker."""
    st = fs_safe.lstat(path)
    if fs_safe.is_reparse(st):
        raise CacheDirError(LINK_REASON)
    if not os.path.isdir(fs_safe.long_path(path)):
        raise CacheDirError("the scene cache folder is not a directory")
    if not owner_only_acl.is_owned_by_current_user(path):
        raise CacheDirError(OWNER_REASON)
    marker = path / ACL_MARKER
    try:
        mst = fs_safe.lstat(marker)
    except FileNotFoundError:
        return False
    return not fs_safe.is_reparse(mst) and os.path.isfile(marker) and owner_only_acl.is_owned_by_current_user(marker)


def prepare_root(root, unreal_dir: str) -> PreparedCacheDir:
    """Create or check the scene cache root; writes nothing but the folder. Raises ``CacheDirError``."""
    path = Path(os.path.abspath(os.fspath(root)))
    check_not_nested(path, unreal_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        created = owner_only_acl.create_owner_only_dir(path)
    except OSError as exc:
        raise CacheDirError(f"the scene cache folder could not be created ({type(exc).__name__})") from exc
    has_marker = False if created else _check_existing(path)
    ok, reapplied = _ensure_owner_only(path)
    if not ok:
        raise CacheDirError(ACL_REASON)
    trusted = created or (has_marker and not reapplied)
    if not trusted:
        logger.warning("Scene cache folder %s content is untrusted until recovery cleans it.", path)
    return PreparedCacheDir(path=path, content_trusted=trusted, created=created)


def complete_root(prepared: PreparedCacheDir) -> None:
    """Marker bookkeeping and write test; only while holding the root's owner lock."""
    if fs_safe.is_reparse(fs_safe.lstat(prepared.path)):
        raise CacheDirError(LINK_REASON)
    if not owner_only_acl.is_owned_by_current_user(prepared.path):
        raise CacheDirError(OWNER_REASON)
    if not owner_only_acl.verify_owner_only(prepared.path):
        raise CacheDirError(ACL_REASON)
    marker = prepared.path / ACL_MARKER
    try:
        if prepared.created:
            with open(marker, 'x', encoding='ascii') as handle:
                handle.write('created owner-only by Sethlans\n')
        elif not prepared.content_trusted and os.path.lexists(marker):
            fs_safe.remove_tree(marker)
        with tempfile.NamedTemporaryFile(dir=prepared.path, prefix='.write-test-', delete=True):
            pass
    except OSError as exc:
        raise CacheDirError(f"the scene cache folder is not writable ({type(exc).__name__})") from exc


def clean_legacy(assets_dir: Path, temp_dir: Path) -> None:
    """SC-WK-8: delete the old ``assets/`` folder and every file in ``temp/``; never follows a link."""
    fs_safe.remove_tree(assets_dir)  # a link is removed as a link
    try:
        st = fs_safe.lstat(temp_dir)
    except FileNotFoundError:
        return
    if fs_safe.is_reparse(st) or not os.path.isdir(fs_safe.long_path(temp_dir)):
        fs_safe.remove_tree(temp_dir)  # a link (or a stray file) goes as itself, never its target
        return
    with os.scandir(fs_safe.long_path(temp_dir)) as entries:
        names = [entry.name for entry in entries]
    for name in names:
        child = Path(temp_dir) / name
        if fs_safe.is_reparse(fs_safe.lstat(child)) or not os.path.isdir(fs_safe.long_path(child)):
            fs_safe.remove_tree(child)


def open_scene_cache(settings: StartSettings, *, clean: bool = True) -> SceneCache:
    """Steps 1-7 of the module docstring; raises ``SceneCacheUnavailable``."""
    try:
        prepared = prepare_root(settings.root, settings.unreal_dir)
        if not owner_lock.acquire_for_process(prepared.path):
            raise SceneCacheUnavailable(owner_lock.OWNER_LOCK_REASON)
        complete_root(prepared)
    except CacheDirError as exc:
        raise SceneCacheUnavailable(str(exc)) from exc
    if clean:
        clean_legacy(settings.assets_dir, settings.temp_dir)
    result = recovery.recover(prepared, settings.limits, keep_job_logs=0, sweep=None, name=CACHE_NAME,
                              entry_label=ENTRY_LABEL)
    if result.cache is None:
        raise SceneCacheUnavailable(result.reason)
    try:
        return _finish_open(result.cache, settings)
    except BaseException:
        result.cache.close()  # R2-4: recover registered it on the volume; an unused cache must leave
        raise


def _finish_open(archive: ArchiveCache, settings: StartSettings) -> SceneCache:
    """Steps 6 and 7: the link-delete probe and age eviction at start."""
    scene_cache = SceneCache(archive=archive, stall_seconds=settings.stall_seconds)
    if not fs_unlink.link_delete_works(archive.layout.trash, fs_safe.long_path):
        scene_cache.use_copy_mode("the link-delete probe failed")
    gone = eviction.evict_older_than(archive, settings.limits.max_age_seconds)
    if gone:
        logger.info("Removed %d scene(s) unused for more than the age limit.", gone)
    return scene_cache


def release(root: Optional[Path]) -> None:
    """Tests: drop the root's owner lock."""
    if root is not None:
        owner_lock.release_for_process(root)
