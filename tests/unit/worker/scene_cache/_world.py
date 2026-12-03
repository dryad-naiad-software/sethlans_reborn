# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Helpers for the scene cache tests (Blender scenes chunk 3): a scene cache under ``tmp_path``, scene
bytes (a ``.blend`` and a zip with Blender's cache folders), the slim job asset, and a local ``fetch``
that stands in for the manager's download and counts each "GET".

Module name starts with an underscore so pytest does not collect it.
"""
import hashlib
import io
import os
import time
import uuid
import zipfile
from collections import namedtuple
from pathlib import Path

from sethlans_worker_agent.project_archive.cache import ArchiveCache, CacheLimits
from sethlans_worker_agent.project_archive.entry_record import CopiedArchive, SourceInfo
from sethlans_worker_agent.project_archive.errors import ArchivePinMismatchError
from sethlans_worker_agent.project_archive.layout import CacheLayout
from sethlans_worker_agent.project_archive.volume_ledger import VolumeLedger
from sethlans_worker_agent.scene_cache.root import SceneCache
from shared import owner_only_acl

GIB = 1024 ** 3
DiskUsage = namedtuple('DiskUsage', 'total used free')
BLEND = b'BLENDER-v405' + b'\x00' * 4096
ZIP_FILES = {
    'shot/main.blend': BLEND,
    'shot/tex/red.png': b'PNG' * 300,
    'shot/blendcache_main/cloth_000001_00.bphys': b'P' * 64,
    'shot/cache_fluid_1a2b3c4d/data/fluid_data_0001.vdb': b'V' * 128,
    'shot/loose.bphys': b'B' * 32,
    'shot/shaders/toon.oso': b'OSO' * 16,
}
ZIP_BLEND = 'shot/main.blend'


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def zip_bytes(files=None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in (files or ZIP_FILES).items():
            zf.writestr(name, data)
    return buffer.getvalue()


def asset(data: bytes, kind: str, blend_path: str = '', asset_id: int = 7) -> dict:
    """The slim job asset of SC-UP-9."""
    return {'id': asset_id, 'name': 'scene', 'scene_kind': kind, 'scene_sha256': sha256(data),
            'scene_size': len(data), 'blend_path': blend_path}


def make_scene_cache(tmp_path, *, cache_max=100 * GIB, min_free=GIB, free=500 * GIB, max_age=0, stall=5.0,
                     mode='hardlink', volume=None, clock=time.time, name='scenes') -> SceneCache:
    root = Path(tmp_path) / name
    owner_only_acl.create_owner_only_dir(root)
    layout = CacheLayout(root, name='Scene cache')
    layout.ensure_children()
    archive = ArchiveCache(layout, CacheLimits(cache_max, min_free, max_age), clock=clock,
                           disk_usage=lambda _path: DiskUsage(free * 2, free, free),
                           volume=volume if volume is not None else VolumeLedger(), name='Scene cache',
                           entry_label='Scene cache entry')
    return SceneCache(archive=archive, stall_seconds=stall, work_mode=mode)


class LocalFetch:
    """``fetch_factory`` for ``acquire``: serves ``data`` as the manager would, counting each GET."""

    def __init__(self, data: bytes):
        self.data = data
        self.gets = 0

    def __call__(self, scene_cache, payload):
        def fetch(abort):
            self.gets += 1
            part = scene_cache.archive.layout.downloads / f"{uuid.uuid4().hex}.part"
            part.write_bytes(self.data)
            got = sha256(self.data)
            if got != payload.sha256:
                os.unlink(part)
                raise ArchivePinMismatchError(payload.sha256, got)
            return CopiedArchive(path=part, sha256=got, size=len(self.data),
                                 source=SourceInfo(unc=f"asset:{payload.asset_id}", size=len(self.data), mtime_ns=0))
        return fetch


def write_frame(path: Path, data: bytes) -> None:
    """A frame the fake Blender writes, stamped 1 s from now: clearly after the job's start time.

    Linux takes file times from a coarser clock than ``time.time()``, so a file written right after
    the start could otherwise look older than it and be kept by ``remove_partial_output``.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    later = time.time() + 1
    os.utime(path, (later, later))


def rewrite_keeping_stat(path: Path, data: bytes) -> None:
    """Change a read-only cached file's bytes (same size), then put its time and read-only bit back."""
    st = os.stat(path)
    os.chmod(path, 0o600)
    with open(path, 'r+b') as handle:
        handle.write(data)
    os.chmod(path, 0o400)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
