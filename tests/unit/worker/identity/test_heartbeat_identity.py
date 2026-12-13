# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The identity in the heartbeat: what is sent and what is stored from the answer (WM-NM-5, WM-NM-6, WM-ID-4, WM-NM-1).
"""
import json

import pytest

from sethlans_worker_agent import config_store
from sethlans_worker_agent.identity import heartbeat

UUID = "3f2b8c1e-5d4a-4e6f-9a7b-1c2d3e4f5a6b"
OTHER_UUID = "11111111-2222-4333-8444-555555555555"


@pytest.fixture(autouse=True)
def _forget_last_result():
    heartbeat._last_result = None
    yield
    heartbeat._last_result = None


def _write(data):
    path = config_store.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _stored():
    return json.loads(config_store.user_config_path().read_text(encoding="utf-8"))


def test_the_registration_heartbeat_sends_the_machine_id_and_the_pending_request():
    """WM-ID-4, WM-NM-5: registration carries machine_id; every heartbeat carries the pending name_request."""
    _write({"name_request": {"seq": 2, "name": "Studio"}})
    registration, periodic = {}, {}
    heartbeat.add_to(registration, registration=True)
    heartbeat.add_to(periodic)
    assert registration == {"machine_id": _stored()["machine_id"], "name_request": {"seq": 2, "name": "Studio"}}
    assert periodic == {"name_request": {"seq": 2, "name": "Studio"}}


def test_an_unreadable_settings_file_only_leaves_the_identity_out():
    """WM-ID-1: add_to never raises and never replaces the file."""
    path = config_store.user_config_path()
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    payload = {}
    heartbeat.add_to(payload, registration=True)
    assert payload == {} and path.read_text(encoding="utf-8") == "{broken"


def test_the_answer_stores_the_uuid_and_the_name_only_when_they_changed(mocker):
    """WM-NM-1, WM-NM-6: uuid and name are written when they differ, and not again when they match."""
    _write({"worker_uuid": UUID, "worker_name": "Old"})
    save = mocker.spy(config_store, "set_many")
    heartbeat.handle_answer({"uuid": UUID, "name": "New"})
    heartbeat.handle_answer({"uuid": UUID, "name": "New"})
    assert save.call_count == 1 and _stored()["worker_name"] == "New"


@pytest.mark.parametrize("answer", [{"uuid": UUID.upper(), "name": "x" * 64}, {"uuid": 5, "name": 7}, [], None],
                         ids=["bad-shapes", "not-text", "list", "none"])
def test_a_bad_answer_stores_nothing(answer):
    """WM-NM-1, WM-NM-3: a uuid or name of the wrong shape is never stored."""
    _write({"worker_uuid": UUID, "worker_name": "Old"})
    heartbeat.handle_answer(answer)
    assert (_stored()["worker_uuid"], _stored()["worker_name"]) == (UUID, "Old")


def test_an_answer_naming_the_pending_seq_clears_the_request_and_is_kept_for_the_page():
    """WM-NM-6: applied for the pending seq clears it, with the name written; the result stays for the page."""
    _write({"name_request": {"seq": 3, "name": "Studio"}, "name_request_last_seq": 3})
    heartbeat.handle_answer({"uuid": UUID, "name": "Studio", "name_request_result": {"seq": 3, "result": "applied"}})
    stored = _stored()
    assert stored["name_request"] is None and stored["worker_name"] == "Studio"
    assert stored["name_request_last_seq"] == 3
    assert heartbeat.last_result() == {"seq": 3, "result": "applied"}


@pytest.mark.parametrize("result", ["taken", "invalid"])
def test_a_refused_request_is_cleared_too(result):
    """WM-NM-6: an answer that names the seq ends the request whatever the result; the page says why."""
    _write({"name_request": {"seq": 3, "name": "Studio"}, "name_request_last_seq": 3})
    heartbeat.handle_answer({"name": "Old", "name_request_result": {"seq": 3, "result": result}})
    assert _stored()["name_request"] is None and heartbeat.last_result()["result"] == result


def test_an_answer_for_another_seq_keeps_a_newer_request():
    """WM-NM-6: only the request whose seq is named is cleared; a newer one stays."""
    request = {"seq": 4, "name": "Newer"}
    _write({"name_request": request, "name_request_last_seq": 4})
    heartbeat.handle_answer({"name": "Older", "name_request_result": {"seq": 3, "result": "applied"}})
    assert _stored()["name_request"] == request and _stored()["worker_name"] == "Older"


def test_stale_raises_the_counter_past_the_rows_seq():
    """WM-NM-6: on stale the next request must beat the row's name_request_seq."""
    _write({"name_request": {"seq": 2, "name": "Studio"}, "name_request_last_seq": 2})
    result = {"seq": 2, "result": "stale", "name_request_seq": 9}
    heartbeat.handle_answer({"name": "Row name", "name_request_result": result})
    stored = _stored()
    assert stored["name_request"] is None and stored["name_request_last_seq"] == 9


def test_when_the_clear_fails_the_name_and_uuid_are_still_stored(mocker):
    """WM-NM-6: a request that cannot be cleared (changed under us) does not cost the worker its name."""
    _write({"name_request": {"seq": 3, "name": "Studio"}, "name_request_last_seq": 3})
    real = config_store.set_many

    def refuse_clears(pairs, expect=None):
        if expect:
            raise config_store.ConfigChangedError("name_request", None)
        return real(pairs, expect=expect)

    mocker.patch.object(config_store, "set_many", side_effect=refuse_clears)
    heartbeat.handle_answer({"uuid": OTHER_UUID, "name": "Studio",
                             "name_request_result": {"seq": 3, "result": "applied"}})
    stored = _stored()
    assert stored["name_request"] == {"seq": 3, "name": "Studio"}
    assert (stored["worker_uuid"], stored["worker_name"]) == (OTHER_UUID, "Studio")


@pytest.mark.parametrize("result", [{"seq": True, "result": "applied"}, {"seq": 3, "result": "maybe"}, "applied"])
def test_a_malformed_result_is_ignored(result):
    """WM-NM-6: a result that is not {strict int seq, known result} clears nothing and is not shown."""
    _write({"name_request": {"seq": 3, "name": "Studio"}, "name_request_last_seq": 3})
    heartbeat.handle_answer({"name_request_result": result})
    assert _stored()["name_request"] == {"seq": 3, "name": "Studio"} and heartbeat.last_result() is None
