# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The account check of ``--setup-file`` and ``--remove-data`` (FR-IN-1, FR-IN-5).

Both act for the account running them, so the Windows SYSTEM account is
refused: its settings folder is nobody's. An account that cannot be told
is refused too, never let through. Other systems have no such case.
"""
from __future__ import annotations

import sys
from typing import Optional

from shared import owner_only_acl

SYSTEM_REFUSED = ("Sethlans does not run unattended setup or data removal as the SYSTEM account. "
                  "Run it as the account that will use Sethlans. Nothing was changed.")


def _windows() -> bool:
    return sys.platform == "win32"


def system_refusal() -> Optional[str]:
    """Why this account may not run unattended setup or ``--remove-data``, or ``None``."""
    if not _windows():
        return None
    try:
        sid = owner_only_acl.current_user_sid()
    except OSError as exc:
        return f"The account running Sethlans could not be checked ({exc}). Nothing was changed."
    return SYSTEM_REFUSED if sid == owner_only_acl.SYSTEM_SID else None
