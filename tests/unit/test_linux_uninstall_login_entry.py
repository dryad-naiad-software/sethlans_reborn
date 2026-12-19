# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``packaging/linux/uninstall.sh`` and the start-at-login entry (FR-AL-7): ``--user`` works
without ``--remove-data``; the entry is checked and removed in the user's own ``runuser -l``
shell, only when its ``TryExec=`` line points into the install folder; it never fails the uninstall.
Behaviour runs through the fake ``runuser`` of ``_linux_installer_harness`` (which runs the string
with ``bash -c``).
"""
from __future__ import annotations

import pytest

from tests.unit._linux_installer_harness import UNINSTALL_SH, Harness


@pytest.fixture
def harness(tmp_path) -> Harness:
    return Harness(tmp_path)


def _entry(config_home, try_exec: str):
    path = config_home / "autostart" / "sethlans.desktop"
    path.parent.mkdir(parents=True)
    path.write_text(f"[Desktop Entry]\nType=Application\nName=Sethlans\nTryExec={try_exec}\n"
                    f'Exec="{try_exec}" --no-browser\n', encoding="utf-8")
    return path


def test_the_entry_check_and_removal_run_in_the_users_shell() -> None:
    """FR-AL-7: root never reads the file; one runuser -l command holds the TryExec check and the rm."""
    text = UNINSTALL_SH.read_text(encoding="utf-8")
    assert 'runuser -l "${user}" -c "${command}"' in text
    assert "TryExec=" in text and "rm -f -- \"$f\"" in text
    assert "XDG_CONFIG_HOME:-$HOME/.config" in text


def test_user_alone_removes_our_entry_and_the_program(harness, tmp_path) -> None:
    """FR-AL-7: --user without --remove-data is accepted and removes the entry that points into the folder."""
    folder = harness.scratch_install()
    config = tmp_path / "cfg dir"
    entry = _entry(config, f"{harness.canonical(folder)}/bin/launcher/run_launcher")
    run = harness.uninstall(folder / "uninstall.sh", "--user=alice", sudo_user=None, XDG_CONFIG_HOME=str(config))
    assert run.code == 0, run.stderr
    assert not entry.exists() and not folder.exists()
    assert not run.calls("launcher")


def test_sudo_user_entry_is_removed_without_flags(harness, tmp_path) -> None:
    """FR-AL-7: the account that ran sudo loses its entry on a plain uninstall."""
    folder = harness.scratch_install()
    entry = _entry(tmp_path / "cfg", f"{harness.canonical(folder)}/bin/launcher/run_launcher")
    run = harness.uninstall(folder / "uninstall.sh", XDG_CONFIG_HOME=str(tmp_path / "cfg"))
    assert run.code == 0, run.stderr
    assert not entry.exists()


@pytest.mark.parametrize("target", ["{folder}2/bin/launcher/run_launcher", "/opt/other/bin/launcher/run_launcher"])
def test_an_entry_for_another_program_is_left(harness, tmp_path, target) -> None:
    """FR-AL-7: a TryExec= outside this folder (including a sibling with the same prefix) stays."""
    folder = harness.scratch_install()
    entry = _entry(tmp_path / "cfg", target.format(folder=harness.canonical(folder)))
    run = harness.uninstall(folder / "uninstall.sh", XDG_CONFIG_HOME=str(tmp_path / "cfg"))
    assert run.code == 0, run.stderr
    assert entry.exists() and not folder.exists()


def test_no_entry_and_no_account_are_not_failures(harness) -> None:
    """FR-AL-7: nothing to remove, or no account known, never fails the uninstall."""
    for sudo_user in ("alice", None):
        folder = harness.scratch_install(f"opt {sudo_user}")
        run = harness.uninstall(folder / "uninstall.sh", sudo_user=sudo_user)
        assert run.code == 0, run.stderr
        assert not folder.exists()
