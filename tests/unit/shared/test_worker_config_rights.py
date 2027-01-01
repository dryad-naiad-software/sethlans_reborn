# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Requirement: every write of the worker's ``config.json`` (it holds the worker's
token), by the worker or by the manager, leaves it owner-only also in a folder
open to others, with no moment of looser rights, and never fails over the rights.
Real ACLs on Windows, real modes elsewhere.
"""
import json
import logging
import subprocess

import pytest

from sethlans_worker_agent.config_store import io as worker_io
from shared import owner_only_acl, settings_file_io, worker_identity
from tests.unit.shared._data_folder_helpers import WINDOWS
from workers.services.filesystem_trust import write_worker_config


def _worker_write(path):
    worker_io.atomic_write(path, {"manager": {"api_token": "the-token"}})


def _manager_write(path):
    write_worker_config(path, "the-token", "ab" * 32, "https://127.0.0.1:8080", "manager-1")


WRITERS = pytest.mark.parametrize("write", [_worker_write, _manager_write], ids=["worker", "manager"])


@pytest.fixture
def config_path(tmp_path, monkeypatch):
    """``config.json`` with loose rights, in a folder whose new files every account may read."""
    monkeypatch.setattr(settings_file_io, "_warned_targets", set())
    folder = tmp_path / "worker"
    folder.mkdir()
    if WINDOWS:
        subprocess.run(["icacls", str(folder), "/grant", "*S-1-1-0:(OI)(CI)R"], check=True, capture_output=True)
    path = folder / "config.json"
    path.write_text("{}", encoding="utf-8")
    if not WINDOWS:
        path.chmod(0o644)
    assert not owner_only_acl.verify_owner_only(path)
    return path


@WRITERS
def test_the_file_is_owner_only_before_it_takes_its_place(config_path, mocker, write):
    """Requirement: the temp file has the rights before the replace, and the file keeps them; no program runs."""
    before = []
    target = worker_io if write is _worker_write else worker_identity
    replace = target.replace_with_retry

    def check(temp, path):
        before.append(owner_only_acl.verify_owner_only(temp))
        replace(temp, path)

    mocker.patch.object(target, "replace_with_retry", check)
    run = mocker.patch("subprocess.run")
    write(config_path)
    assert before == [True]
    assert owner_only_acl.verify_owner_only(config_path)
    assert json.loads(config_path.read_text(encoding="utf-8"))["manager"]["api_token"] == "the-token"
    run.assert_not_called()


@WRITERS
def test_rights_that_cannot_be_set_are_one_warning_and_the_writes_go_on(config_path, mocker, caplog, write):
    """Requirement: a drive that takes no rights must not cost the worker its settings or fill the log."""
    mocker.patch.object(owner_only_acl, "create_owner_only_file", side_effect=PermissionError("no"))
    write(config_path)
    write(config_path)
    assert json.loads(config_path.read_text(encoding="utf-8"))["manager"]["api_token"] == "the-token"
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1 and str(config_path) in warnings[0] and "the-token" not in warnings[0]
    assert [p.name for p in config_path.parent.iterdir() if p.suffix == ".tmp"] == []
