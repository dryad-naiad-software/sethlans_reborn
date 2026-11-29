# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The earlier setup's files in the settings folder (FR-SM-7), by name, stdlib only.

Setup mode lists them (``sethlans_manager.setup_mode.leftovers``) and
data removal deletes them (``shared.data_removal``, FR-IN-5).
"""
from pathlib import Path
from typing import List

PENDING_SETUP_NAME = "pending_setup.json"
# Relative to the settings folder; pending_setup.json is deleted at setup start instead.
SETTINGS_LEFTOVERS = (
    ("manager", "manager.ini"),
    ("topology.json",),
    (".setup_complete",),
    ("wizard",),
    ("worker", ".setup_complete"),
)


def settings_leftovers(settings_dir: Path) -> List[Path]:
    """The leftover paths under ``settings_dir`` (whether they exist or not)."""
    return [Path(settings_dir).joinpath(*parts) for parts in SETTINGS_LEFTOVERS]


def settings_leftover_names() -> List[str]:
    """The top-level names in the settings folder the leftovers live under, and ``pending_setup.json``."""
    names = [parts[0] for parts in SETTINGS_LEFTOVERS] + [PENDING_SETUP_NAME]
    return list(dict.fromkeys(names))
