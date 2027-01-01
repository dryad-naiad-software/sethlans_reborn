# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Per-kind tables for client tokens (Blender add-on BA-MGR-1, -4, -6; Unreal
plugin UP-MGR-2, -3, -4).

Data only, so ``client_token_scope.py`` stays small.  Each table is keyed
by ``ClientKind``; a kind missing from a table allows nothing there.

- ``CLIENT_KIND_ACTIONS``: the ``(basename, action)`` pairs a token of the
  kind may call (the gate of ``ClientTokenGateMixin``).  An ``APIView``
  names its own pair (``SethlansShareView``: ``('sethlans-share', <method>)``).
- ``CLIENT_KIND_RENDERERS``: the project renderers the kind may list,
  create and add work to.
- ``CLIENT_KIND_SOURCE_TYPES``: the asset source types the kind may list
  and create.
- ``CREATE_KEYS``: per kind and basename, the only body keys a create may
  carry.
- ``REDEEM_KEYS``: the only body keys of ``POST /api/client-pairing/redeem/``
  for the kind.
- ``HOST_VERSION_KEYS``: the redeem key holding the editor's version,
  stored as ``ClientToken.host_version``.
"""

from .constants import AssetSourceType, Renderer
from .models.client_tokens import ClientKind

CLIENT_KIND_ACTIONS = {
    ClientKind.BLENDER: frozenset({
        ('project', 'list'),
        ('project', 'create'),
        ('asset', 'create'),
        ('asset', 'upload_check'),
        ('job', 'create'),
        ('animation', 'create'),
    }),
    ClientKind.UNREAL: frozenset({
        ('project', 'list'),
        ('project', 'create'),
        ('asset', 'list'),
        ('asset', 'create'),
        ('sequence-submission', 'create'),
        ('sethlans-share', 'get'),
    }),
}

CLIENT_KIND_RENDERERS = {
    ClientKind.BLENDER: frozenset({Renderer.BLENDER}),
    ClientKind.UNREAL: frozenset({Renderer.UNREAL}),
}

CLIENT_KIND_SOURCE_TYPES = {
    ClientKind.BLENDER: frozenset({AssetSourceType.BLEND_FILE}),
    ClientKind.UNREAL: frozenset({AssetSourceType.SHARED_PROJECT}),
}

_BLENDER_JOB_KEYS = frozenset({
    'name', 'asset_id', 'start_frame', 'end_frame', 'render_engine', 'render_device',
    'cycles_feature_set', 'render_settings', 'output_file_pattern', 'blender_version',
})

CREATE_KEYS = {
    ClientKind.BLENDER: {
        'project': frozenset({'name', 'renderer', 'blender_version'}),
        'asset': frozenset({'project', 'name', 'blend_file', 'blend_path'}),
        'job': _BLENDER_JOB_KEYS,
        'animation': _BLENDER_JOB_KEYS | {'project', 'frame_step'},
    },
    ClientKind.UNREAL: {
        'project': frozenset({'name', 'renderer', 'engine_build'}),
        'asset': frozenset({
            'project', 'name', 'source_type', 'archive_path', 'uproject_path', 'archive_sha256',
        }),
        'sequence-submission': frozenset({'asset', 'map', 'sequence', 'preset', 'sound'}),
    },
}

HOST_VERSION_KEYS = {
    ClientKind.BLENDER: 'blender_version',
    ClientKind.UNREAL: 'unreal_version',
}

_REDEEM_COMMON_KEYS = frozenset({'code', 'computer_name', 'client_kind', 'client_version'})

REDEEM_KEYS = {kind: _REDEEM_COMMON_KEYS | {key} for kind, key in HOST_VERSION_KEYS.items()}
