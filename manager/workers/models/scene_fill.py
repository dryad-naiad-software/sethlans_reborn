# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene columns of a scene file saved without them (Blender scenes
SC-AS-1).

The API's upload sets every scene column itself (``services.scene_info``).
A scene file saved another way, through the ORM (fixtures, tests) or the
Django admin, gets its kind (from its first bytes), size and SHA-256 here
when it is new and has no hash yet, so ``SceneStorage`` names it by its
kind and a job's worker can check what it downloads. Its scene is not read
(``scene_status`` stays blank) and its ``file_name`` is its base name.
"""
import os

from shared.blend_reader.text import clean_str

from ..constants_scene import FILE_NAME_LENGTH, SceneKind
from ..scene_files import kind_from_head, read_head, sha256_of


def fill_scene_fields(asset):
    """Set kind, size, hash and file name of ``asset``'s new, unhashed scene file."""
    value = asset.blend_file
    if not value or getattr(value, '_committed', True) or asset.scene_sha256:
        return
    if not asset.scene_kind:
        asset.scene_kind = kind_from_head(read_head(value)) or SceneKind.BLEND.value
    asset.scene_sha256 = sha256_of(value)
    asset.scene_size = value.size
    if not asset.file_name:
        asset.file_name = clean_str(os.path.basename(str(value.name or '')), FILE_NAME_LENGTH)
