# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A scene upload's checks and columns (Blender scenes SC-UP-1, SC-UP-4,
SC-UP-5, SC-AS).

* :func:`scene_kind` decides ``blend`` or ``zip`` from the extension and
  the first bytes, and checks the 10 GiB cap (SC-UP-1).
* :func:`zip_candidates` checks a zip with the shared scene-zip rules
  (SC-ZIP-2) and lists its ``.blend`` files (SC-UP-4). The manager never
  extracts the zip, and no name from it is used as a path here.
* :func:`scene_columns` builds every scene column of the new row: the
  hash from the upload handler, the cleaned base name, the chosen
  ``.blend``, and the scene read (SC-RD-1), which runs only when the
  ``.blend`` is known. A failed read never fails the upload.

Errors raise DRF ``ValidationError`` with the spec's texts; nothing here
names a path on the manager.
"""
import os
import re
import tempfile
from contextlib import contextmanager

from django.conf import settings
from rest_framework import serializers

from shared.archive_rules.errors import ArchiveError, UnsafeArchiveError
from shared.archive_rules.scene_zip import blend_candidates, open_scene_zip
from shared.blend_reader.text import clean_str

from ...constants_scene import (
    BLEND_PATH_LENGTH, BLEND_PATH_TOO_LONG, FILE_NAME_LENGTH, MAX_BLEND_CANDIDATES, MAX_SCENE_FILE_SIZE,
    NO_BLEND_IN_ZIP, NOT_A_CANDIDATE, TOO_MANY_BLENDS, WRONG_EXTENSION, WRONG_MAGIC, SceneKind, SceneStatus,
)
from ...scene_files import kind_from_head, kind_from_name, read_head, sha256_of
from .runner import read_scene

_SERIES = re.compile(r'\A[0-9]{1,3}\.[0-9]{1,3}\Z')


def check_size(size, max_size=MAX_SCENE_FILE_SIZE) -> None:
    """``ValidationError`` for a scene file of more than ``max_size`` bytes."""
    if size > max_size:
        raise serializers.ValidationError(f"File exceeds {max_size // (1024 * 1024)}MB limit.")


def scene_kind(uploaded, max_size=MAX_SCENE_FILE_SIZE) -> str:
    """``'blend'`` or ``'zip'`` for an uploaded file (SC-UP-1); ``ValidationError`` otherwise."""
    by_name = kind_from_name(getattr(uploaded, 'name', ''))
    if by_name is None:
        raise serializers.ValidationError(WRONG_EXTENSION)
    check_size(uploaded.size, max_size)
    if kind_from_head(read_head(uploaded)) != by_name:
        raise serializers.ValidationError(WRONG_MAGIC)
    return by_name


@contextmanager
def local_path(uploaded):
    """A path on disk holding ``uploaded``: its temporary file, else a copy in ``FILE_UPLOAD_TEMP_DIR``."""
    path = getattr(uploaded, 'temporary_file_path', None)
    if path is not None:
        yield path()
        return
    folder = settings.FILE_UPLOAD_TEMP_DIR or None
    if folder:
        os.makedirs(folder, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(dir=folder, suffix='.upload', delete=False)
    try:
        with handle:
            uploaded.seek(0)
            for chunk in uploaded.chunks():
                handle.write(chunk)
        uploaded.seek(0)
        yield handle.name
    finally:
        os.unlink(handle.name)


def _unsafe_message(exc: UnsafeArchiveError) -> str:
    """``Unsafe zip: <reason> (<entry>)`` (SC-UP-4); the entry is a name inside the zip, not a path here."""
    text = f"Unsafe zip: {exc.reason}"
    return f"{text} ({clean_str(exc.entry, 200)})" if exc.entry else text


def zip_candidates(path) -> tuple:
    """The ``.blend`` files of the scene zip at ``path``, sorted; ``ValidationError`` under ``blend_file``."""
    try:
        zf, scan = open_scene_zip(path)
    except UnsafeArchiveError as exc:
        raise serializers.ValidationError({'blend_file': [_unsafe_message(exc)]}) from None
    except (ArchiveError, OSError) as exc:
        raise serializers.ValidationError({'blend_file': [f"Unsafe zip: {exc.__class__.__name__}"]}) from None
    zf.close()
    candidates = blend_candidates(scan)
    if not candidates:
        raise serializers.ValidationError({'blend_file': [NO_BLEND_IN_ZIP]})
    if len(candidates) > MAX_BLEND_CANDIDATES:
        raise serializers.ValidationError({'blend_file': [TOO_MANY_BLENDS]})
    # SC-UP-4: a path that does not fit the ``blend_path`` column could
    # never be stored or chosen (a 500 on PostgreSQL/MySQL), so refuse it.
    if any(len(candidate) > BLEND_PATH_LENGTH for candidate in candidates):
        raise serializers.ValidationError({'blend_file': [BLEND_PATH_TOO_LONG]})
    return candidates


def chosen_blend(candidates, blend_path):
    """The chosen ``.blend`` (``''`` while the user must choose); ``ValidationError`` under ``blend_path``."""
    if blend_path:
        if blend_path not in candidates:
            raise serializers.ValidationError({'blend_path': [NOT_A_CANDIDATE]})
        return blend_path
    return candidates[0] if len(candidates) == 1 else ''


def project_version(project):
    """The project's Blender series (``'4.5'``) for the version warning (SC-RD-8), or ``None``."""
    series = getattr(getattr(project, 'blender_version', None), 'series', None)
    return series if isinstance(series, str) and _SERIES.match(series) else None


def read_columns(path, kind, blend_path, project):
    """``scene_status``, ``scene_info`` and ``scene_error`` after reading the scene at ``path``."""
    result = read_scene(path, kind, blend_path, project_version(project))
    if result.ok:
        return {'scene_status': SceneStatus.READY.value, 'scene_info': result.info, 'scene_error': ''}
    return {'scene_status': SceneStatus.FAILED.value, 'scene_info': None, 'scene_error': result.error}


def scene_columns(uploaded, kind, path, candidates, blend_path, project) -> dict:
    """Every scene column of a new asset (SC-AS-1, SC-AS-3); reads the scene when the ``.blend`` is known."""
    columns = {
        'scene_kind': kind,
        'scene_sha256': getattr(uploaded, 'sha256', None) or sha256_of(uploaded),
        'scene_size': uploaded.size,
        'file_name': clean_str(os.path.basename(str(uploaded.name or '')), FILE_NAME_LENGTH),
        'blend_path': blend_path,
        'blend_candidates': list(candidates),
    }
    if kind == SceneKind.ZIP and not blend_path:
        columns.update(scene_status=SceneStatus.CHOOSE.value, scene_info=None, scene_error='')
    else:
        columns.update(read_columns(path, kind, blend_path, project))
    return columns
