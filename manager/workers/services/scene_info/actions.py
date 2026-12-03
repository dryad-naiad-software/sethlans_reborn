# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
choose-blend and read-scene (Blender scenes SC-UP-5, SC-AS-3), and the
stored scene file's checked path (SC-UP-8).

Each action checks the asset, reads the scene with no transaction and no
row lock open, then writes with one conditional ``update()``: choose-blend
on ``scene_status='choose'``, read-scene on ``scene_status='failed'``. When
another request changed the row first, 0 rows change and the answer is
409. Each returns an :class:`Answer`; a 200 carries no body here (the view
serializes the asset again).
"""
import os
from dataclasses import dataclass
from typing import Optional

from django.conf import settings

from ...constants_scene import (
    ALREADY_CHOSEN, NOT_A_CANDIDATE, NOT_A_ZIP_ASSET, NOT_FAILED, SceneKind, SceneStatus,
)
from ...models import Asset
from .reply import COULD_NOT_READ
from .upload import read_columns

MISSING_FILE = COULD_NOT_READ + "the scene file is missing"


@dataclass(frozen=True)
class Answer:
    status: int
    body: Optional[dict] = None


def stored_path(asset) -> Optional[str]:
    """The unresolved path of ``asset``'s scene file under ``SCENE_ROOT``, or ``None``.

    ``None`` when the row has no file, a name part is not plain, the path
    resolves outside ``SCENE_ROOT`` or no regular file is there. The path
    comes from the row, never from the request.
    """
    name = str(asset.blend_file.name or '') if asset.blend_file else ''
    parts = name.split('/')
    if not name or any(part in ('', '.', '..') or '\\' in part or ':' in part for part in parts):
        return None
    root = os.path.realpath(settings.SCENE_ROOT)
    path = os.path.join(root, *parts)
    real = os.path.realpath(path)
    if os.path.commonpath([root, real]) != root or real == root or not os.path.isfile(real):
        return None
    return path


def _read(asset, blend_path):
    path = stored_path(asset)
    if path is None:
        return {'scene_status': SceneStatus.FAILED.value, 'scene_info': None, 'scene_error': MISSING_FILE}
    return read_columns(path, asset.scene_kind, blend_path, asset.project)


def choose_blend(asset, blend_path) -> Answer:
    """``POST /api/assets/<id>/choose-blend/`` with a checked ``blend_path`` string."""
    if asset.scene_kind != SceneKind.ZIP:
        return Answer(400, {'blend_path': [NOT_A_ZIP_ASSET]})
    if blend_path not in (asset.blend_candidates or []):
        return Answer(400, {'blend_path': [NOT_A_CANDIDATE]})
    if asset.scene_status != SceneStatus.CHOOSE:
        return Answer(409, {'blend_path': [ALREADY_CHOSEN]})
    columns = _read(asset, blend_path)
    changed = Asset.objects.filter(pk=asset.pk, scene_status=SceneStatus.CHOOSE).update(
        blend_path=blend_path, **columns)
    if not changed:
        return Answer(409, {'blend_path': [ALREADY_CHOSEN]})
    return Answer(200)


def read_again(asset) -> Answer:
    """``POST /api/assets/<id>/read-scene/``: read a ``failed`` scene again."""
    if asset.scene_status != SceneStatus.FAILED:
        return Answer(409, {'scene_status': [NOT_FAILED]})
    columns = _read(asset, asset.blend_path)
    changed = Asset.objects.filter(pk=asset.pk, scene_status=SceneStatus.FAILED).update(**columns)
    if not changed:
        return Answer(409, {'scene_status': [NOT_FAILED]})
    return Answer(200)
