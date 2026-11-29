# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The one JSON line ``run_manager --setup --answers`` prints on stdout (FR-UA-5, owner decision 2026-11-29 b).

``{"ok": bool, "mode": str | null, "errors": [str, ...]}``, plus
``"skipped": "<why>"`` when nothing was applied. Exit codes beside it:
:data:`EXIT_SAVED` (0) saved or skipped, :data:`EXIT_INVALID` (1) the
answers or a file they name are refused, :data:`EXIT_FAILED` (2) a
failure (a broken worker command, the settings file not writable, a usage
problem). Not setup mode's exit 10. No secret is ever in it: the errors
are the validation sentences, which never quote a password, key or hash.

Standard library only, so ``entry`` can print it before Django is set up.
"""
import json
from typing import Iterable, Optional

EXIT_SAVED = 0
EXIT_INVALID = 1
EXIT_FAILED = 2


def emit(stream, ok: bool, mode: Optional[str], errors: Iterable[str] = (), skipped: Optional[str] = None) -> None:
    """Write the result line to ``stream`` and flush it."""
    result = {"ok": ok, "mode": mode, "errors": [str(error) for error in errors]}
    if skipped is not None:
        result["skipped"] = skipped
    stream.write(json.dumps(result) + "\n")
    stream.flush()
