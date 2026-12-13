# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's machine id on the manager side (worker management WM-ID-1, WM-ID-4).

The id is the canonical lowercase hyphenated 36-character UUID the worker
made once; its shape check is ``shared.worker_identity.is_canonical_uuid``.  The manager keeps
only its SHA-256 (``Worker.machine_id_hash``)
and never logs or serializes either form.
"""

import hashlib


def hash_machine_id(machine_id: str) -> str:
    """Return the lowercase hex SHA-256 of the machine id (the stored form)."""
    return hashlib.sha256(machine_id.encode("utf-8")).hexdigest()
