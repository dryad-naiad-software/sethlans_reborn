# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The identity of a graphics card for the Blender benchmark (BM-2), one rule for the worker and the manager.

A PCI card is identified by its card kind (``shared.unreal.card_kind``). The one macOS GPU (key
``apple-gpu``) has no PCI ids, so it is identified by its name as the card report sends it: ``apple:<name>``.
Nothing else falls back to a name.
"""
import re
from typing import Optional

from shared.unreal.card_kind import card_kind

APPLE_GPU_KEY = 'apple-gpu'
APPLE_PREFIX = 'apple:'
MAX_IDENTITY = 255
MAX_NAME = 128
_NAME_BAD = re.compile(r'[^ -~]|[<>`]')


def clean_name(name) -> str:
    """A card name as the manager stores it: characters outside printable ASCII, and ``<``, ``>`` and the
    backtick, become ``?``; cut to 128 characters; stripped.

    Mirrors the manager's card-name cleaning (``heartbeat_cards``: ``_sanitize_reason`` and its name limit), so
    the worker's text and the manager's stored text give one result. Idempotent.
    """
    return _NAME_BAD.sub('?', name)[:MAX_NAME].strip() if isinstance(name, str) else ''


def device_identity(card_key, vendor_id, device_id, revision_id, name) -> Optional[str]:
    """The card's identity, or ``None`` when it has none (no ids, or an Apple GPU without a real name)."""
    if card_key != APPLE_GPU_KEY:
        return card_kind(vendor_id, device_id, revision_id)
    text = clean_name(name)
    if not text or text == APPLE_GPU_KEY:
        return None
    return (APPLE_PREFIX + text)[:MAX_IDENTITY]
