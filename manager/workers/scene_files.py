# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What an uploaded scene file is, by its name and its first bytes
(Blender scenes SC-UP-1), and its SHA-256. No Django models here, so the
model layer and the services can both use it.

A ``.blend`` starts with ``BLENDER`` (plain), the gzip magic or the zstd
magic (Blender 3.0+); a ``.zip`` starts with a local file header,
``PK\\x03\\x04``. The kind needs the extension **and** the magic.
"""
import hashlib
from typing import Optional

from .constants_scene import SceneKind

BLEND_MAGICS = (b'BLENDER', b'\x1f\x8b', b'\x28\xb5\x2f\xfd')
ZIP_MAGIC = b'PK\x03\x04'
EXTENSIONS = {'.blend': SceneKind.BLEND, '.zip': SceneKind.ZIP}
HEAD_BYTES = 8
CHUNK = 8 * 1024 * 1024


def kind_from_name(name) -> Optional[str]:
    """``'blend'`` or ``'zip'`` from the file name's extension (any case); ``None`` otherwise."""
    lowered = str(name or '').lower()
    for extension, kind in EXTENSIONS.items():
        if lowered.endswith(extension):
            return kind.value
    return None


def kind_from_head(head: bytes) -> Optional[str]:
    """``'blend'`` or ``'zip'`` from a file's first bytes; ``None`` when neither magic matches."""
    if head.startswith(ZIP_MAGIC):
        return SceneKind.ZIP.value
    if any(head.startswith(magic) for magic in BLEND_MAGICS):
        return SceneKind.BLEND.value
    return None


def read_head(file_obj) -> bytes:
    """The first bytes of ``file_obj``; its position is put back to the start."""
    file_obj.seek(0)
    head = file_obj.read(HEAD_BYTES)
    file_obj.seek(0)
    return head


def sha256_of(file_obj) -> str:
    """Lowercase hex SHA-256 of ``file_obj`` from its start; its position is put back to the start."""
    digest = hashlib.sha256()
    file_obj.seek(0)
    for chunk in iter(lambda: file_obj.read(CHUNK), b''):
        digest.update(chunk)
    file_obj.seek(0)
    return digest.hexdigest()
