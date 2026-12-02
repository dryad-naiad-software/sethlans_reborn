# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The rule set of a Blender scene zip (Blender scenes SC-ZIP-2), shared by
the manager's upload check and scene reader (SC-UP-4, SC-RD-3) and the
worker's scene cache (SC-WK-3).

``open_scene_zip`` runs the EOCD pre-check before ``ZipFile()`` is built,
then the central-directory scan of every entry with
``SCENE_MAX_UNCOMPRESSED``. Any break raises ``UnsafeArchiveError`` whose
subject is ``SCENE_SUBJECT``. ``blend_candidates`` lists the ``.blend``
file entries of a scan (SC-UP-4).
"""
import zipfile
from typing import Tuple

from shared.archive_rules import zip_precheck, zip_scan
from shared.archive_rules.errors import SCENE_SUBJECT, UnsafeArchiveError
from shared.archive_rules.limits import SCENE_MAX_UNCOMPRESSED

BLEND_SUFFIX = '.blend'


def _as_scene(exc: UnsafeArchiveError) -> UnsafeArchiveError:
    return UnsafeArchiveError(exc.reason, exc.entry, subject=SCENE_SUBJECT)


def open_scene_zip(path, max_uncompressed: int = SCENE_MAX_UNCOMPRESSED
                   ) -> Tuple[zipfile.ZipFile, zip_scan.ScanResult]:
    """The open ``ZipFile`` of a checked scene zip, and its scan (SC-ZIP-2).

    The caller closes the ``ZipFile``. Raises ``UnsafeArchiveError``.
    """
    try:
        zip_precheck.precheck(path)
    except UnsafeArchiveError as exc:
        raise _as_scene(exc) from exc
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError) as exc:
        raise UnsafeArchiveError(f"unreadable zip ({type(exc).__name__})", subject=SCENE_SUBJECT) from exc
    try:
        return zf, zip_scan.scan(zf, max_uncompressed)
    except UnsafeArchiveError as exc:
        zf.close()
        raise _as_scene(exc) from exc
    except BaseException:
        zf.close()
        raise


def blend_candidates(scan: zip_scan.ScanResult) -> Tuple[str, ...]:
    """File entries whose last component ends in ``.blend`` (any case), sorted (SC-UP-4)."""
    names = (rel for rel in scan.file_relpaths if rel.rsplit('/', 1)[-1].lower().endswith(BLEND_SUFFIX))
    return tuple(sorted(names))
