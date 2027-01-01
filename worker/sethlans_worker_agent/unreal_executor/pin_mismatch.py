# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A project file on the share without its pinned checksum, where the share is
a local folder (UL-SH-7).

A wrong ``share_folder`` can hold files of the same names, and every archive
and overlay is pinned by its SHA-256, so it shows as a checksum failure, never
as a wrong render. It must not fail one job after another:

* a mismatch is a failed job as anywhere, and this worker takes no other job
  with that file and checksum until it restarts (``refused_projects``);
* another job that already had the same file under way goes back to the queue;
* a second archive with another checksum marks the share unusable on this
  worker until it restarts, and the job is released as ``share_unavailable``.
  Not when a file from this folder had its checksum since the worker started
  (``share_files.folder_proven``): the folder is right then, and the archives
  were saved again. Overlays do not count, because people edit them in place.

Where UNC paths open as they are there is no folder to set wrongly, and
nothing here applies. The folder in use is named only in the worker's log:
the outcome's text goes to the manager, and the share's state to the worker
page, which is also read from other computers.
"""
import logging
from typing import Optional

from sethlans_worker_agent import share_files, share_folder, unreal_share
from sethlans_worker_agent.project_archive.errors import ArchivePinMismatchError, OverlayPinMismatchError
from sethlans_worker_agent.unreal_executor import refused_projects
from sethlans_worker_agent.unreal_executor.delivery import Outcome

logger = logging.getLogger(__name__)

KINDS = {ArchivePinMismatchError: refused_projects.ARCHIVE, OverlayPinMismatchError: refused_projects.OVERLAY}
SECOND_MESSAGE = "Two different project archives on the Sethlans share did not have their pinned checksum."
UNUSABLE = ("two different project archives did not have their pinned checksum, so the share folder in use is probably "
            "not the right one (the worker log names it). Correct share_folder or the mount, then restart the worker.")


def _folder(params) -> str:
    folder = share_folder.description(params.share_root) if params.share_root is not None else ''
    return folder or 'the folder in use'


def outcome_for(exc: Exception, params) -> Optional[Outcome]:
    """The ``Outcome`` of a checksum failure that must not fail the job; ``None``: it is handled as any failure."""
    kind = KINDS.get(type(exc))
    if kind is None or share_folder.native_unc():
        return None
    if not refused_projects.refuse(kind, refused_projects.file_key(kind, params), params.asset_id):
        return Outcome('release', f"{exc} This worker refuses that {kind} until it restarts.", 'local_conflict')
    logger.error("Job %s: the %s read from %s does not have its pinned checksum; no other job with it is taken until "
                 "this worker restarts.", params.job_id, kind, _folder(params))
    if share_files.folder_proven() or refused_projects.count(refused_projects.ARCHIVE) < 2:
        return None
    unreal_share.mark_unusable(UNUSABLE)
    return Outcome('share', SECOND_MESSAGE)
