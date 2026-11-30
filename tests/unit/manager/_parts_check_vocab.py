# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test helper: the closed vocabulary of parts-check ``Status.error`` values.

FR §70-79: a failed part's ``error`` is one of these fixed strings, never
free-form text.  ``verify_runs_timed_out`` was added for #411.
"""

CLOSED_VOCAB_ERRORS = frozenset({
    "download_failed",
    "checksum_mismatch",
    "extraction_unsafe",
    "extraction_failed",
    "verify_runs_failed",
    "verify_runs_timed_out",
    "version_below_8",
    "override_path_invalid",
    "override_path_unverifiable",
    "placeholder_sha",
})
