# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Redaction of secrets from the log tails the launcher loop harness prints on a failure (#468).

The product's own masking (``shared/log_masking.py``), under the name the harness uses.
"""
from shared.log_masking import MASK, mask as redact

__all__ = ["MASK", "redact"]
