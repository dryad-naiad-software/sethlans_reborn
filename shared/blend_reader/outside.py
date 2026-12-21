# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
External files a scene reaches outside its own folder (UR-SC-3).

``outside_files(paths, blend_path)`` is pure and keeps the paths that
``shared.scene_path_rules`` refuses: absolute, network, device, drive and
other-scheme paths, relative paths without ``//``, and ``//`` paths whose
``..`` climbs past the scene's root (the ``.blend``'s own folder for a
``.blend`` asset, the zip for a zip asset). A path that held a character the
text rule removes (``text.Cleaned``) is refused too: the check must not run on
altered text.

Whether a file exists is not asked: a missing inside path is ``resolve``'s
``missing_files``. A sequencer strip of one numbered sequence is checked
element by element. The result holds at most ``MAX_OUTSIDE`` entries of
``{"path", "kind", "reason"}``; one entry is enough to refuse a job.
"""
from typing import List, Optional

from shared.blend_reader.external import ELEMENTS, PACKED_LIBRARY_REASON, ExternalPath
from shared.blend_reader.text import Cleaned
from shared.scene_path_rules import lexical_parts

MAX_OUTSIDE = 50
ALTERED = "it held a character that is not allowed in a path"


def _reason(path: str, base: tuple) -> Optional[str]:
    if isinstance(path, Cleaned):
        return ALTERED
    try:
        lexical_parts(path, base)
    except ValueError as exc:
        return str(exc)
    return None


def outside_files(paths: List[ExternalPath], blend_path: str) -> dict:
    """``{"outside_files": [...]}``: the paths of ``paths`` that are not inside the scene's folder."""
    base = tuple(part for part in blend_path.replace('\\', '/').split('/')[:-1] if part)
    found = []
    for item in paths:
        if item.packed:
            found.append({'path': str(item.path), 'kind': item.kind, 'reason': PACKED_LIBRARY_REASON})
            continue
        for path in (item.elements if item.match == ELEMENTS else (item.path,)):
            reason = _reason(path, base)
            if reason is not None:
                found.append({'path': str(path), 'kind': item.kind, 'reason': reason})
                break
        if len(found) >= MAX_OUTSIDE:
            break
    return {'outside_files': found}
