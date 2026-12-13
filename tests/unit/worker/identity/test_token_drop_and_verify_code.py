# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The token drop after a heartbeat 401 (WM-PA-5) and the worker's verify code (WM-ID-5)."""
import json

import pytest

from sethlans_worker_agent import config, config_store
from sethlans_worker_agent.identity import token_drop, verify_code

TOKEN = "0123456789abcdef0123456789abcdef01234567"
MANAGER_ID = "00000000-0000-0000-0000-000000000042"  # the manager's own test pins the same vector


def _write(data):
    path = config_store.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _stored():
    return json.loads(config_store.user_config_path().read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _token_in_memory(monkeypatch):
    monkeypatch.setattr(config, "API_TOKEN", TOKEN)


def test_the_failed_token_is_dropped_and_the_identity_is_kept():
    """WM-PA-5: only the token goes; machine id, uuid and name request stay; the in-memory token is cleared."""
    keep = {"machine_id": "m", "worker_uuid": "u", "name_request": {"seq": 1, "name": "N"}}
    _write({"manager": {"api_token": TOKEN, "host": "h"}, **keep})
    assert token_drop.drop_failed_token(TOKEN) is True
    stored = _stored()
    assert stored["manager"] == {"api_token": None, "host": "h"} and {k: stored[k] for k in keep} == keep
    assert config.API_TOKEN == ""


def test_a_newer_saved_token_is_kept_and_becomes_the_one_in_memory():
    """WM-PA-5: a re-enrollment that saved a newer token meanwhile is not undone, and the process uses it."""
    _write({"manager": {"api_token": "newer"}})
    assert token_drop.drop_failed_token(TOKEN) is False
    assert _stored()["manager"]["api_token"] == "newer" and config.API_TOKEN == "newer"


def test_memory_is_left_alone_when_it_no_longer_holds_the_failed_token(monkeypatch):
    """WM-PA-5: a token a re-enrollment put in memory meanwhile is not cleared by a late drop."""
    _write({"manager": {"api_token": TOKEN}})
    monkeypatch.setattr(config, "API_TOKEN", "fresh")
    assert token_drop.drop_failed_token(TOKEN) is True
    assert config.API_TOKEN == "fresh"


def test_an_unreadable_file_is_not_written():
    """WM-PA-5: strict read under the lock; a file that cannot be read is left alone."""
    path = config_store.user_config_path()
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    assert token_drop.drop_failed_token(TOKEN) is False
    assert path.read_text(encoding="utf-8") == "{broken" and config.API_TOKEN == ""


def test_verify_code_pins_the_managers_vector():
    """WM-ID-5: the same token and manager id as the manager's test give its code, 8 Crockford characters."""
    assert verify_code.verify_code_for(TOKEN, MANAGER_ID) == "1DRHS1KR"


@pytest.mark.parametrize("token, manager_id", [(None, MANAGER_ID), ("", MANAGER_ID), (TOKEN, None), (TOKEN, "")])
def test_verify_code_needs_a_token_and_a_manager_id(token, manager_id):
    """WM-ID-5: without either there is no code."""
    assert verify_code.verify_code_for(token, manager_id) is None


def test_the_current_code_reads_config_json_only():
    """WM-ID-5, WM-PA-5: the saved token and manager id; none saved means no code."""
    assert verify_code.current_code() is None
    _write({"manager": {"api_token": TOKEN, "manager_id": MANAGER_ID}})
    assert verify_code.current_code() == "1DRHS1KR"
