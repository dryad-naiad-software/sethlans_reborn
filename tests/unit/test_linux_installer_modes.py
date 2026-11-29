# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
File and folder modes of ``packaging/linux/install.sh`` (issue #382).

makeself runs install.sh under umask 077, so the staged files are 0600/0700
and ``cp`` keeps that; a looser root umask would leave them too open. Every
file ``install_files`` places gets an explicit mode (``install -m``, or a
write under umask 022 followed by ``chmod``), and new folders are made under
umask 022. The icon's mode is pinned by #93's test in
``test_linux_installer.py``. Script-text checks: the modes only show on a
real Linux install, which CI's install check covers.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

INSTALL_SH = Path(__file__).resolve().parents[2] / "packaging" / "linux" / "install.sh"


@pytest.fixture(scope="module")
def install_text() -> str:
    return INSTALL_SH.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def body(install_text: str) -> str:
    match = re.search(r"^install_files\(\) \{\n(.*?)^\}", install_text, re.MULTILINE | re.DOTALL)
    assert match, "install.sh has no install_files() function"
    return match.group(1)


@pytest.mark.parametrize("name, mode", [
    ("LICENSE.txt", "0644"),
    ("version.json", "0644"),
    ("uninstall.sh", "0755"),
    ("common.sh", "0644"),
])
def test_copied_files_are_installed_with_a_mode(body: str, name: str, mode: str) -> None:
    """#382: placed with install -m, never cp (which keeps the staged mode)."""
    assert re.search(rf'^\s*install -m {mode} {re.escape(name)} "\$\{{PREFIX\}}/{re.escape(name)}"\s*$',
                     body, re.MULTILINE), f"#382: {name} must be placed with install -m {mode}."
    assert not re.search(rf"\bcp\b[^\n]*{re.escape(name)}", body), f"#382: {name} is still copied with cp."


@pytest.mark.parametrize("target", [r"\$\{PREFIX\}/\$\{INSTALL_MARKER\}", r"\$\{DESKTOP_DIR\}/sethlans\.desktop"],
                         ids=["marker", "desktop"])
def test_written_files_get_an_explicit_mode(body: str, target: str) -> None:
    """#382: files the script writes itself are made under umask 022, then chmod-ed to 0644."""
    assert re.search(rf'^\s*chmod 0?644 "{target}"\s*$', body, re.MULTILINE), (
        f"#382: install_files must chmod {target} to 0644."
    )


def test_new_folders_are_made_world_traversable(install_text: str, body: str) -> None:
    """#382: new folders (a missing /opt or icon theme folder) are 0755, never 0700."""
    assert not re.search(r"^\s*mkdir\b", body, re.MULTILINE), (
        "#382: use make_dirs (mkdir -p under umask 022), or new parent folders stay 0700."
    )
    assert re.search(r'^make_dirs\(\) \{\n[^}]*\(umask 022 && mkdir -p -- "\$1"\)', install_text, re.MULTILINE), (
        "#382: make_dirs must run mkdir -p under umask 022."
    )


def test_bin_tree_is_readable_by_all_and_writable_by_root_only(body: str) -> None:
    """#382: bin/ works under umask 077 through this recursive go+rX; go-w keeps it root's."""
    assert re.search(r'^\s*chmod -R go\+rX,go-w "\$\{PREFIX\}/bin"\s*$', body, re.MULTILINE), (
        "#382: bin/ needs chmod -R go+rX,go-w."
    )
