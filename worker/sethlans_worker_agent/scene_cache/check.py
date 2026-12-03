# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene cache's check of a cached hit before each job (Blender scenes
SC-WK-3 step 2, D3, OQ-4).

``populate.try_hit`` first runs ``verify_entry`` (the record digest this
process published or loaded at start, the record's ``sha256`` against the
pin, and a stat walk of every file's size and time). Then it calls the
``deep_check`` built here, with the entry's refcount held and outside the
index lock:

* **``.blend`` entry, every job:** the full SHA-256 of ``tree/scene.blend``
  must equal the **pin** itself, not only the record's copy of it (the
  original MD5-checked a plain ``.blend`` before every render).
* **zip entry, first job since this worker process started:** a full
  re-hash of every file against the record's per-file SHA-256, with the
  exact file set (``integrity.rehash_mismatches``, the code Unreal's
  post-job check uses).
* **zip entry, later jobs:** nothing more.

"Since this process started" is ``SceneCache``'s in-memory ``rehashed``
set, never written to disk: a pin joins it after a successful full
re-hash, or when this process downloaded and published the entry. Two jobs
hitting the same zip scene at once after a start may each re-hash it; the
hash only reads, so that costs time, never correctness.

The hash reads 8 MiB chunks and checks ``abort`` on each (an abort leaves
the entry ``ready``). Each full hash logs one INFO line, "Scene <key16>
re-hashed in <n> s (<GiB> GiB)". A mismatch is returned as the list of
differing relpaths; ``try_hit`` quarantines the entry and the job fetches
the scene again.
"""
import hashlib
import logging
import os
import time
from typing import Callable, List, Optional

from sethlans_worker_agent.project_archive import fs_safe, integrity
from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.project_archive.entry_record import CompleteRecord, tree_dir
from sethlans_worker_agent.project_archive.layout import key16
from sethlans_worker_agent.scene_cache.payload import BLEND, BLEND_NAME

logger = logging.getLogger(__name__)

CHUNK = 8 * 1024 * 1024
GIB = 1024 ** 3
Hasher = Callable[[str, Abort], str]


def sha256_file(path: str, abort: Abort) -> str:
    """SHA-256 of one file, in 8 MiB chunks, checking ``abort`` on each."""
    digest = hashlib.sha256()
    with open(fs_safe.long_path(path), 'rb') as handle:
        while True:
            abort.check()
            data = handle.read(CHUNK)
            if not data:
                return digest.hexdigest()
            digest.update(data)


def _log(pin: str, started: float, size: int) -> None:
    logger.info("Scene %s re-hashed in %.1f s (%.2f GiB)", key16(pin), time.monotonic() - started, size / GIB)


def scene_check(scene_cache, kind: str, hasher: Optional[Hasher] = None):
    """The ``deep_check`` for one job's scene of ``kind`` (``blend`` or ``zip``)."""
    def check(entry_dir, pin: str, record: CompleteRecord, abort: Abort) -> List[str]:
        started = time.monotonic()
        if kind == BLEND:
            got = (hasher or sha256_file)(os.path.join(tree_dir(entry_dir), BLEND_NAME), abort)
            _log(pin, started, record.total_bytes)
            return [] if got == pin else [BLEND_NAME]
        if scene_cache.is_rehashed(pin):
            return []
        bad = integrity.rehash_mismatches(entry_dir, record, abort)
        _log(pin, started, record.total_bytes)
        if not bad:
            scene_cache.mark_rehashed(pin)
        return bad
    return check
