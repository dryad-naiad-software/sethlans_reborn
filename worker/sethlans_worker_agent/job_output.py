# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A Blender job's own output folder (#248).

Every job renders into ``<worker output folder>/<job id>/`` and its
``output_file_pattern`` is resolved inside that folder, so two jobs with the
same pattern and frame never share a file. The folder is removed after the
upload and after a stop; only a folder named by the job's own id is ever
deleted.
"""
import logging
import os
import re
import shutil

from sethlans_worker_agent import config

logger = logging.getLogger(__name__)

# How long a file kept after a failed upload stays in its job folder before the start-up sweep removes it (#552).
KEEP_DAYS = 7

_SAFE_ID = re.compile(r'[A-Za-z0-9_-]+')
_DRIVE = re.compile(r'^[A-Za-z]:')
_LAST_RUN = re.compile(r'(#+)(?=[^#]*$)')


def job_output_dir(job_id) -> str:
    """The job's folder under the worker's output folder; ValueError for an id that is not a plain name."""
    name = str(job_id)
    if not _SAFE_ID.fullmatch(name):
        raise ValueError(f"Unusable job id for an output folder: {job_id!r}")
    return os.path.normpath(os.path.join(config.WORKER_OUTPUT_DIR, name))


def resolve_output_pattern(output_file_pattern, job_id) -> str:
    """The job's local output pattern, inside the job's own folder.

    Blender's ``//`` prefix, leading slashes (also a UNC start), a drive
    letter and ``.`` parts are dropped; a ``..`` part removes the part before
    it, or is dropped when there is none, so the result cannot climb out of
    the folder. A pattern with nothing left, or with a control character, is refused (ValueError).

    The file name always holds a ``#`` run: when it has none, ``####`` is
    placed before the extension, so the name on disk is known (see
    ``frame_path``).
    """
    if any(ord(c) < 32 for c in output_file_pattern or ''):
        raise ValueError(f"Unusable output file pattern: {output_file_pattern!r}")
    parts = []
    for part in _DRIVE.sub('', output_file_pattern or '').replace('\\', '/').split('/'):
        if part == '..':
            if parts:
                parts.pop()
        elif part not in ('', '.'):
            parts.append(part)
    if not parts:
        raise ValueError(f"Unusable output file pattern: {output_file_pattern!r}")
    if '#' not in parts[-1]:
        stem, ext = os.path.splitext(parts[-1])
        parts[-1] = f"{stem}####{ext}"
    base = job_output_dir(job_id)
    resolved = os.path.normpath(os.path.join(base, *parts))
    if os.path.commonpath([base, resolved]) != base:
        raise ValueError(f"Output file pattern leaves the job's folder: {output_file_pattern!r}")
    return resolved


def frame_path(pattern, frame) -> str:
    """The file Blender writes for ``frame``: the last ``#`` run of the file name, padded to its own length."""
    head, name = os.path.split(pattern)
    name = _LAST_RUN.sub(lambda m: f"{frame:0{len(m.group(1))}d}", name)
    return os.path.join(head, name)


def remove_job_output_dir(job_id) -> None:
    """Delete the job's own output folder (nothing else); a missing folder is fine."""
    try:
        path = job_output_dir(job_id)
    except ValueError:
        return
    if not os.path.isdir(path):
        return
    try:
        shutil.rmtree(path)
    except OSError as exc:
        logger.warning("Could not remove the output folder %s: %s", path, exc)
