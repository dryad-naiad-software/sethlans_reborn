# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The shape of the scene reader's reply (Blender scenes SC-RD-10).

A successful read prints one JSON object with exactly ``REPLY_KEYS``: the
SC-RD-6 values, the SC-RD-7 external-file counts and list, and the SC-RD-8
warnings. A failed read prints ``{"error": "<reason>"}`` (at most
``MAX_ERROR`` characters). The manager checks either against its own strict
schema; nothing here is trusted by it.
"""
from typing import List

from shared.blend_reader.scene import SCENE_KEYS
from shared.blend_reader.text import clean_str

EXTERNAL_KEYS = ('external_files', 'missing_files', 'missing_more', 'outside_files', 'outside_unchecked')
REPLY_KEYS = SCENE_KEYS + EXTERNAL_KEYS + ('warnings',)
ERROR_KEY = 'error'
MAX_ERROR = 300


def build_reply(values: dict, external: dict, warnings: List[str]) -> dict:
    """The reply dict, keys in ``REPLY_KEYS`` order."""
    merged = {**values, **external, 'warnings': warnings}
    return {key: merged[key] for key in REPLY_KEYS}


def error_reply(reason: str) -> dict:
    return {ERROR_KEY: clean_str(reason, MAX_ERROR)}
