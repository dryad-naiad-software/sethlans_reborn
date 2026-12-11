# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Evidence for the in-editor tests: where the engine's own path rule leads from 5.8's relative ``sys.base_prefix``."""
import os
import sys

import unreal


def engine_python_evidence():
    """Where 5.8's relative ``sys.base_prefix`` leads under the engine's own rule (evidence only, never fails)."""
    try:
        full = unreal.Paths.convert_relative_path_to_full(sys.base_prefix)
        exe = os.path.join(full, "python.exe" if os.name == "nt" else os.path.join("bin", "python3"))
        return {"cwd": os.getcwd(), "executable": sys.executable, "base_prefix": sys.base_prefix,
                "base_prefix_full": full, "python_at_full": os.path.isfile(exe)}
    except Exception as exc:  # noqa: BLE001 - evidence only
        return {"error": f"{type(exc).__name__}: {exc}"}
