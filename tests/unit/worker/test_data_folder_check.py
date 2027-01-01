# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``data_folder_check`` with a ``sethlans.ini`` that cannot be used (#928)."""
import pytest

from sethlans_worker_agent import data_folder_check
from shared import start_failure


@pytest.fixture
def broken_ini(tmp_path, monkeypatch):
    ini = tmp_path / "sethlans.ini"
    ini.write_bytes(b"[paths\n")
    monkeypatch.setenv("SETHLANS_SETTINGS_FILE", str(ini))
    for name in ("SETHLANS_DATA_ROOT", "SETHLANS_WORKER_DATA_DIR", start_failure.REASON_FILE_ENV):
        monkeypatch.delenv(name, raising=False)
    return ini


def test_under_the_launcher_it_ends_with_the_reason(broken_ini, tmp_path, monkeypatch):
    """#928: exit 13 as the manager, never the default folder; the launcher does not wait for a folder then."""
    reason = tmp_path / "worker.reason.json"
    monkeypatch.setenv(start_failure.REASON_FILE_ENV, str(reason))

    with pytest.raises(SystemExit) as info:
        data_folder_check.require_data_folder()

    assert info.value.code == 13
    assert start_failure.read(reason).startswith(f"Cannot parse {broken_ini}")
    assert start_failure.read_waits_for(reason) is None


def test_run_by_hand_it_goes_on(broken_ini):
    """#928: from source the file can belong to another account's manager."""
    data_folder_check.require_data_folder()
