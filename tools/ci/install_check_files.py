# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Owner-only files and setup checks for the real-install CI checks (``tools/ci/install_check_*``).

The answers file and its ``*_file`` secrets must be owner-only (FR-UA-3);
on Windows that needs a protected DACL, so the checks make them with the
product's own ``shared.owner_only_acl``, as ``tools/_setup_smoke_answers.py``
does. Run from the repository root:

    python tools/ci/install_check_files.py dir <path>       # a new owner-only folder
    python tools/ci/install_check_files.py file <path>      # a new owner-only file; content from stdin
    python tools/ci/install_check_files.py finished <ini>   # print the setup mode; exit 1 when not finished

Every refusal is a non-zero exit with the reason on stderr.
"""

from __future__ import annotations

import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from shared import owner_only_acl, settings_file  # noqa: E402

USAGE = "usage: install_check_files.py {dir|file|finished} <path>"


def make_dir(path: pathlib.Path) -> int:
    if not owner_only_acl.create_owner_only_dir(path):
        print(f"{path} already exists; the check needs a new owner-only folder", file=sys.stderr)
        return 1
    return 0


def make_file(path: pathlib.Path) -> int:
    data = sys.stdin.buffer.read()
    fd = owner_only_acl.create_owner_only_file(path)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    if not owner_only_acl.verify_owner_only(path):
        print(f"{path} was written but is not owner-only", file=sys.stderr)
        return 1
    return 0


def finished(path: pathlib.Path) -> int:
    mode = settings_file.setup_finished(path)
    if mode is None:
        print(f"setup is not finished in {path}", file=sys.stderr)
        return 1
    print(mode)
    return 0


def main(argv: list[str]) -> int:
    # Throwaway GitHub-hosted runners only, like the scripts that call this (self-hosted ones are real machines).
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        print("INSTALL CHECK FAILED: RUNNER_ENVIRONMENT is not 'github-hosted'; the real-install checks run "
              "only on GitHub-hosted runners. Nothing was changed.", file=sys.stderr)
        return 2
    actions = {"dir": make_dir, "file": make_file, "finished": finished}
    if len(argv) != 2 or argv[0] not in actions or not os.path.isabs(argv[1]):
        print(USAGE + " (the path must be absolute)", file=sys.stderr)
        return 2
    return actions[argv[0]](pathlib.Path(argv[1]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
