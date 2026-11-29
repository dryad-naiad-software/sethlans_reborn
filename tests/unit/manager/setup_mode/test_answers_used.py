# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``setup_mode.answers_used``: the list of applied answers files (FR-UA-6, owner decision 2026-11-29 b).

The list is a small real file in the test's own settings folder (the
setup-mode conftest points ``SETHLANS_SETTINGS_DIR`` under ``tmp_path``).
"""
import pytest

from sethlans_manager.setup_mode import answers_used

DIGEST = "a" * 64


def test_recorded_file_is_found_only_with_its_path_and_digest(tmp_path):
    """FR-UA-6: path plus SHA-256 identify a used file; an edited file (new digest) or another path is not used."""
    answers_file = tmp_path / "answers.ini"
    answers_used.record(answers_file, DIGEST)
    assert answers_used.find(answers_file, DIGEST)["path"] == answers_used.resolved(answers_file)
    assert answers_used.find(answers_file, "b" * 64) is None
    assert answers_used.find(tmp_path / "other.ini", DIGEST) is None


@pytest.mark.parametrize("content", [b"not json", b'{"version": 2, "used": []}', b'{"used": {}}'],
                         ids=["not-json", "other-version", "not-a-list"])
def test_unreadable_list_refuses(content):
    """FR-UA-6: a list that cannot be read cannot tell what was used, so it raises and nothing is applied."""
    path = answers_used.used_path()
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    with pytest.raises(answers_used.UsedListError):
        answers_used.find("answers.ini", DIGEST)


def test_keeps_the_newest_entries(monkeypatch, tmp_path):
    """FR-UA-6: the list stays bounded; the oldest entries go first."""
    monkeypatch.setattr(answers_used, "MAX_ENTRIES", 2)
    for index in range(3):
        answers_used.record(tmp_path / f"{index}.ini", DIGEST)
    assert answers_used.find(tmp_path / "0.ini", DIGEST) is None
    assert answers_used.find(tmp_path / "2.ini", DIGEST) is not None
