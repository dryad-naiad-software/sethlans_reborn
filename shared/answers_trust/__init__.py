# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Trust checks for the unattended-setup answers file and its ``*_file`` secrets (FR-UA-3).

* :func:`read_checked` reads a file once and returns its bytes only when
  only trusted accounts can own, change or read it (``reader``).
* :func:`write_problems` and :func:`read_problems` are the pure rules on
  a :class:`WinAccess` or :class:`PosixAccess` record (``rules``);
  :func:`folder_access` and :func:`trusted_accounts` give their inputs for
  a folder (``shared.data_removal`` uses them on its roots).
"""
from shared.answers_trust.reader import (
    DEFAULT_LIMIT, CheckedFile, error_reason, folder_access, read_checked, trusted_accounts,
)
from shared.answers_trust.rules import PosixAccess, WinAccess, read_problems, write_problems

__all__ = [
    "DEFAULT_LIMIT", "CheckedFile", "PosixAccess", "WinAccess", "error_reason", "folder_access",
    "read_checked", "read_problems", "trusted_accounts", "write_problems",
]
