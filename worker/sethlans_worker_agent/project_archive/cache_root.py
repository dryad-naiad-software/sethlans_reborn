# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A prepared cache root and its trust marker, shared by the Unreal cache and
the Blender scene cache (Blender scenes SC-WK-10; Unreal foundation
FR-WC-4, Sec S2).

These renderer-neutral parts moved here from ``unreal_executor.cache_dir``
so that ``recovery`` imports nothing from ``unreal_executor``;
``cache_dir`` re-exports them.

* ``PreparedCacheDir``: a root that was created owner-only, or checked;
  ``content_trusted`` says whether its content may be kept.
* ``ACL_MARKER``: the file that records a trusted root.
* ``mark_content_trusted``: written by recovery after it cleaned an
  untrusted root (owner lock held).
* ``CacheDirError``: the root is unusable; the message is the reason.
"""
from dataclasses import dataclass, replace
from pathlib import Path

from shared import owner_only_acl

ACL_MARKER = '.acl-applied'
ACL_REASON = "cache dir ACL could not be applied or verified"


class CacheDirError(ValueError):
    """The cache root is unusable; the message is the disabled reason."""


@dataclass(frozen=True)
class PreparedCacheDir:
    path: Path
    content_trusted: bool
    created: bool = False


def mark_content_trusted(prepared: PreparedCacheDir) -> PreparedCacheDir:
    """Record that recovery cleaned the directory (owner lock held)."""
    if not (owner_only_acl.verify_owner_only(prepared.path)
            and owner_only_acl.is_owned_by_current_user(prepared.path)):
        raise CacheDirError(ACL_REASON)
    (prepared.path / ACL_MARKER).write_text('cleaned by Sethlans recovery\n', encoding='ascii')
    return replace(prepared, content_trusted=True)
