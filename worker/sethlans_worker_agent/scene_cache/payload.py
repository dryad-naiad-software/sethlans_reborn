# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The job payload's scene fields, checked before anything is fetched
(Blender scenes SC-WK-3 step 1, SC-UP-9).

The poll payload's ``asset`` is the manager's slim ``JobAssetSerializer``:
``id``, ``name``, ``scene_kind``, ``scene_sha256``, ``scene_size``,
``blend_path``. Rules:

* ``id`` is a positive int (the download URL is built from it);
* ``scene_kind`` is ``blend`` or ``zip``;
* ``scene_sha256`` is 64 lowercase hex characters;
* ``scene_size`` is 1 byte to 10 GiB;
* for a zip, ``blend_path`` passes ``normalize_relpath`` unchanged and ends
  in ``.blend`` (any case, as the manager's candidates).

Anything else is "Invalid scene data from the manager."
"""
import re
from dataclasses import dataclass

from sethlans_worker_agent.scene_cache.errors import INVALID_PAYLOAD, SceneError
from shared.archive_rules import zip_rules

GIB = 1024 ** 3
MAX_SCENE_SIZE = 10 * GIB  # the manager's MAX_SCENE_FILE_SIZE (SC-UP-1)
BLEND, ZIP = 'blend', 'zip'
BLEND_NAME = 'scene.blend'  # a .blend scene's file in its entry's tree
_SHA_RE = re.compile(r'^[0-9a-f]{64}\Z')


@dataclass(frozen=True)
class ScenePayload:
    asset_id: int
    kind: str
    sha256: str
    size: int
    blend_path: str  # relpath of the .blend inside the entry's tree

    @property
    def single_file(self) -> str:
        """The tree name of a ``.blend`` scene (populate's single-file branch); '' for a zip."""
        return BLEND_NAME if self.kind == BLEND else ''


def _positive_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _zip_blend_path(value) -> str:
    if not isinstance(value, str) or not value.lower().endswith('.blend'):
        raise SceneError(INVALID_PAYLOAD)
    try:
        normalized = zip_rules.normalize_relpath(value)
    except ValueError as exc:
        raise SceneError(INVALID_PAYLOAD) from exc
    if normalized != value:
        raise SceneError(INVALID_PAYLOAD)
    return value


def parse(asset) -> ScenePayload:
    """The checked scene fields of the job's ``asset``; raises ``SceneError``."""
    if not isinstance(asset, dict):
        raise SceneError(INVALID_PAYLOAD)
    asset_id, kind = asset.get('id'), asset.get('scene_kind')
    sha, size = asset.get('scene_sha256'), asset.get('scene_size')
    if not _positive_int(asset_id) or kind not in (BLEND, ZIP):
        raise SceneError(INVALID_PAYLOAD)
    if not isinstance(sha, str) or not _SHA_RE.match(sha):
        raise SceneError(INVALID_PAYLOAD)
    if not _positive_int(size) or size > MAX_SCENE_SIZE:
        raise SceneError(INVALID_PAYLOAD)
    blend_path = _zip_blend_path(asset.get('blend_path')) if kind == ZIP else BLEND_NAME
    return ScenePayload(asset_id=asset_id, kind=kind, sha256=sha, size=size, blend_path=blend_path)
