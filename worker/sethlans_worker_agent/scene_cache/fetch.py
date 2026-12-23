# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Download of a scene from the manager (Blender scenes SC-WK-3 step 3,
SC-UP-8).

``make_fetch(scene_cache, payload)`` is ``populate.obtain_entry``'s
``fetch``, called under the scene's populate lock (one download per scene):

* ``scene_size`` bytes are reserved first (``eviction.reserve``, SC-WK-6).
* A daemon copy thread (``stream_worker``) builds its **own** pinned
  session (``tls_adapter.pinned_session``, never the per-thread cached one)
  and closes it when done. It sends ``GET /api/assets/<id>/scene/`` with
  the worker's token, following no redirect (``send_without_redirects``: a
  3xx body is never read) and ``timeout=(10, STALL_SECONDS)``, and streams the body in 8 MiB chunks
  into ``downloads/<uuid>.part``, hashing on the way; each written chunk is
  consumed from the reservation.
* Failures (``SceneDownloadError`` unless noted): more bytes than
  ``scene_size`` "scene is larger than the manager said"; fewer at the end
  "scene download cut short"; any status but 200, including a 3xx and the
  404 of a job no longer held, "HTTP <n>"; a hash other than the pin
  ``ArchivePinMismatchError``; no progress for ``STALL_SECONDS`` "The scene
  download from the manager stalled for <n> s" (the stall text comes from
  here, so it never names the Sethlans share).
* Every failure deletes the ``.part`` (the copy thread, or the job thread
  for a check after the copy) and releases the reservation.
"""
import hashlib
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Callable, Optional, Tuple

import requests

from shared.http_redirects import send_without_redirects
from sethlans_worker_agent import api_handler, config, tls_adapter
from sethlans_worker_agent.project_archive import eviction, fs_safe, stream_worker
from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.project_archive.entry_record import CopiedArchive, SourceInfo
from sethlans_worker_agent.project_archive.errors import ArchivePinMismatchError
from sethlans_worker_agent.scene_cache.errors import SceneDownloadError
from sethlans_worker_agent.scene_cache.payload import ScenePayload

logger = logging.getLogger(__name__)

CHUNK = 8 * 1024 * 1024
CONNECT_TIMEOUT = 10
STALL_TEXT = "The scene download from the manager stalled for {seconds:g} s"


def scene_url(asset_id: int) -> str:
    return f"{config.MANAGER_API_URL}assets/{int(asset_id)}/scene/"


def _remove(part: Path) -> None:
    try:
        os.unlink(fs_safe.long_path(part))
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("Could not delete the partial scene download %s: %s", part, exc)


def _stream(response, part: Path, size: int, job, reservation) -> Tuple[str, int]:
    digest, total = hashlib.sha256(), 0
    with open(fs_safe.long_path(part), 'xb') as out:
        for chunk in response.iter_content(CHUNK):
            if job.is_abandoned():
                break
            if not chunk:
                continue
            total += len(chunk)
            if total > size:
                raise SceneDownloadError("scene is larger than the manager said")
            out.write(chunk)
            digest.update(chunk)
            reservation.consume(len(chunk))
            job.progress(total)
    return digest.hexdigest(), total


def _target(payload: ScenePayload, part: Path, reservation, stall_seconds: float,
            session_factory: Callable[[], requests.Session]):
    """The copy thread's work: ``(sha256, bytes)`` of the downloaded body."""
    def target(job: stream_worker.StreamJob) -> Tuple[str, int]:
        try:
            session = session_factory()  # no pinned fingerprint known: PinUnavailableError, a request error
        except requests.RequestException as exc:
            raise SceneDownloadError(f"the request failed ({type(exc).__name__})") from exc
        try:
            response = send_without_redirects(session, scene_url(payload.asset_id), (CONNECT_TIMEOUT, stall_seconds),
                                              api_handler.get_auth_headers())
            with response:
                if response.status_code != 200:
                    raise SceneDownloadError(f"HTTP {response.status_code}")
                return _stream(response, part, payload.size, job, reservation)
        except requests.RequestException as exc:  # before OSError: requests' errors are OSErrors
            raise SceneDownloadError(f"the request failed ({type(exc).__name__})") from exc
        except OSError as exc:
            raise SceneDownloadError(f"writing the scene failed ({type(exc).__name__})") from exc
        finally:
            session.close()
    return target


def make_fetch(scene_cache, payload: ScenePayload, *,
               session_factory: Optional[Callable[[], requests.Session]] = None,
               poll_seconds: float = 1.0, clock: Callable[[], float] = time.monotonic):
    """The ``fetch(abort)`` of one scene; see the module docstring."""
    archive = scene_cache.archive
    stall = float(scene_cache.stall_seconds)
    factory = session_factory or tls_adapter.pinned_session

    def fetch(abort: Abort) -> CopiedArchive:
        downloads = archive.layout.check_child('downloads')
        reservation = eviction.reserve(archive, payload.size)
        part = downloads / f"{uuid.uuid4().hex}.part"
        try:
            sha, total = stream_worker.run(
                _target(payload, part, reservation, stall, factory), what='downloading the scene', abort=abort,
                stall_seconds=stall, cleanup=lambda: _remove(part), poll_seconds=poll_seconds, clock=clock,
                stall_message=STALL_TEXT.format(seconds=stall), label='Scene download')
            try:
                if total != payload.size:
                    raise SceneDownloadError("scene download cut short")
                if sha != payload.sha256:
                    raise ArchivePinMismatchError(payload.sha256, sha)
            except BaseException:
                _remove(part)
                raise
        finally:
            reservation.release()
        source = SourceInfo(unc=f"asset:{payload.asset_id}", size=total, mtime_ns=0)
        return CopiedArchive(path=part, sha256=sha, size=total, source=source)
    return fetch
