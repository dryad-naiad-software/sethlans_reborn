# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.account_check` (FR-IN-1, FR-IN-5)."""

from __future__ import annotations

import pytest

from launcher import account_check
from shared import owner_only_acl


@pytest.mark.parametrize("windows, sid, expected", [
    pytest.param(True, owner_only_acl.SYSTEM_SID, account_check.SYSTEM_REFUSED, id="windows-system"),
    pytest.param(True, "S-1-5-21-1-2-3-1001", None, id="windows-user"),
    pytest.param(True, OSError("no token"), "could not be checked", id="windows-unknown-account"),
    pytest.param(False, None, None, id="posix"),
])
def test_system_refusal(mocker, windows, sid, expected):
    """FR-IN-1: only the Windows SYSTEM account is refused, and an account that cannot be told."""
    mocker.patch.object(account_check, "_windows", return_value=windows)
    mocker.patch.object(account_check.owner_only_acl, "current_user_sid",
                        side_effect=sid if isinstance(sid, Exception) else None, return_value=sid)

    refusal = account_check.system_refusal()

    if expected is None or expected == account_check.SYSTEM_REFUSED:
        assert refusal == expected
    else:
        assert expected in refusal
