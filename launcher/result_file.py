# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The JSON result files the installers read (``--setup-result``, ``--remove-data-result``; FR-UA-5, FR-IN-5).

The launcher of a windowed build has no console, so its printed output
goes nowhere; an installer reads this file instead. :meth:`ResultFile.create`
runs first, before anything is checked or changed, so a bad path changes
nothing. The file is new and owner-only from birth
(``owner_only_acl.create_owner_only_file``: ``O_EXCL`` with mode 0600, or
``CREATE_NEW`` with an owner-only DACL); any existing name, a dangling
link included, is refused before that exclusive create, which itself
never opens an existing file. It is written once, as one JSON line.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from shared import owner_only_acl


class ResultFile:
    """One result file: created at :meth:`create`, written once by :meth:`write`."""

    def __init__(self, path: Path, handle) -> None:
        self.path = path
        self._handle = handle
        self.written = False

    @classmethod
    def create(cls, raw: str) -> "ResultFile":
        """A new owner-only file at ``raw`` (made absolute); raises ``OSError``."""
        path = Path(os.path.abspath(raw))
        if os.path.lexists(path):
            raise FileExistsError(f"{path} already exists")
        fd = owner_only_acl.create_owner_only_file(path)
        return cls(path, open(fd, "wb"))

    def write(self, result: dict) -> None:
        """Write ``result``; ``written`` is set first, so a failed write is never retried."""
        self.written = True
        self._handle.write((json.dumps(result) + "\n").encode("utf-8"))
        self._handle.flush()

    def close(self) -> None:
        self._handle.close()
