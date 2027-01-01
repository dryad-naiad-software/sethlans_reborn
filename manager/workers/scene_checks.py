# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene checks for people who are not admins (UR-SC-3, UR-SC-4).

Two decisions live here, each in one function, so the rule can change in
one place:

* ``scene_checks_apply(request)``: whether a request's scene is checked
  before a job is made (the manager's half, UR-SC-3);
* ``job_needs_scene_guard(job)``: whether the worker's guard runs for a
  job (UR-SC-4); it is sent as ``scene_guard`` in the job's poll payload.

``scene_outside_paths(asset)`` lists the files the scene read found
outside the scene's own folder; ``scene_check_error(asset)`` is the
refusal text for a job on ``asset``, or ``None``.
"""
from . import roles
from .constants_scene import SceneStatus

MAX_SHOWN = 3
NOT_READ = "The scene has not been read yet; wait for it to be ready, or upload it again."
READ_OLD = "This scene was read before the scene check existed; upload it again."
_PATH_SHOWN = 120


def scene_checks_apply(request) -> bool:
    """Whether the scene of this request's job is checked (UR-SC-3).

    ``False`` for an admin (``roles.is_admin``) and for a call with no
    request (code, not a person); ``True`` for everyone else, a worker's
    request included (a worker is never an admin).
    """
    user = getattr(request, 'user', None)
    return user is not None and not roles.is_admin(user)


def job_needs_scene_guard(job) -> bool:
    """Whether the worker runs its scene guard for ``job`` (UR-SC-4).

    ``False`` only when an admin uploaded the scene (``Asset.uploaded_by_admin``,
    kept from the upload until the project moves) and the owner of the job's project is an admin now
    (``roles.is_admin``). Everything else is guarded: an unknown uploader, a
    project with no owner, every scene of a project that moved to another
    owner (``account_projects.move_projects``), an admin's scene in a person's project. Every Blender job kind
    (plain, animation frame, tile) is a ``Job``, so both facts are on
    ``job.asset`` and ``job.asset.project.owner``; the poll's queryset selects
    them. A shared-project (Unreal) asset has no scene file, so it always reads
    ``True``; the worker's guard runs in Blender jobs only.
    """
    asset = job.asset
    return not (asset.uploaded_by_admin and roles.is_admin(asset.project.owner))


def scene_outside_paths(asset) -> list | None:
    """The paths the scene read found outside the scene's own folder (UR-SC-3).

    ``None`` stands for no list at all: a scene read before the list existed.
    """
    info = asset.scene_info if isinstance(asset.scene_info, dict) else {}
    entries = info.get('outside_files')
    if not isinstance(entries, list):
        return None
    return [entry['path'] for entry in entries]


def scene_check_error(asset):
    """The refusal text when a checked person's job on ``asset`` may not be made, else ``None``."""
    outside = scene_outside_paths(asset)
    if asset.scene_status != SceneStatus.READY:
        return NOT_READ
    info = asset.scene_info
    unchecked = info.get('outside_unchecked') if isinstance(info, dict) else None
    if outside is None or not isinstance(unchecked, int):
        return READ_OLD
    if unchecked > 0:
        return (f"The scene could not be checked completely ({unchecked} paths or parts were not looked at); "
                "pack its files into the .blend or simplify the scene, then upload it again.")
    if not outside:
        return None
    shown = ', '.join(path[:_PATH_SHOWN] for path in outside[:MAX_SHOWN])
    more = f" and {len(outside) - MAX_SHOWN} more" if len(outside) > MAX_SHOWN else ""
    return (f"The scene names files outside its own folder: {shown}{more}. "
            "Pack them into the .blend or put them in the zip.")
