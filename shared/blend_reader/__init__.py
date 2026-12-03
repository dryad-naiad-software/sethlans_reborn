# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene reader: a ``.blend``'s own settings and external files, read in
pure Python without Blender (Blender scenes SC-RD-3 to SC-RD-10, OQ-2 (a)).

Standard library only (``compression.zstd`` for zstd, imported only when a
zstd file is opened, #432), no Django and no third-party package.
Modules: ``header`` (file header), ``source`` (decompression), ``blocks`` (the forward pass and its limits), ``sdna``
(the file's DNA), ``idprops``, ``scene`` and ``samples`` (SC-RD-6),
``external`` and ``resolve`` (SC-RD-7), ``strips`` (the sequencer's strip
files, SC-RD-11), ``scene_warnings`` (SC-RD-8), ``read`` (a file or a
zip entry), ``reply`` (SC-RD-10) and ``child`` (the child process's
stdin/stdout side). The layout decoding is adapted from BAT 1.23
(blender-asset-tracer, GPL-2.0-or-later); see ``header`` and ``sdna``.
"""
from shared.blend_reader.errors import BlendReadError
from shared.blend_reader.external import ExternalPath
from shared.blend_reader.limits import ReaderLimits
from shared.blend_reader.read import SceneRead, read_blend_file, read_zip_entry
from shared.blend_reader.reply import REPLY_KEYS
from shared.blend_reader.resolve import resolve_external
from shared.blend_reader.scene_warnings import needs_newer_blender, scene_warnings

__all__ = [
    'BlendReadError', 'ExternalPath', 'ReaderLimits', 'SceneRead', 'read_blend_file', 'read_zip_entry',
    'REPLY_KEYS', 'resolve_external', 'needs_newer_blender', 'scene_warnings',
]
