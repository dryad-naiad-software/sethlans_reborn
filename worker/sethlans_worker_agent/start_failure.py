# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's reason for a fatal start-up exit (#489), via ``shared.start_failure``.

The launcher shows it as the reason the worker stopped, on setup mode's
health answer too (summarized there). So the text is fixed and holds no
secret (no key, password or token); the detail stays in the CRITICAL log line.
"""
from shared.start_failure import DATA_FOLDER, REASON_FILE_ENV, report

__all__ = ["DATA_FOLDER", "REASON_FILE_ENV", "report"]
