# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/api.py``: the Unreal endpoints on the shared pinned client (UP-NET-1, UP-SND-4)."""
import pytest

PID = "11111111-2222-3333-4444-555555555555"
PROJECT = {'id': PID, 'name': "P", 'engine_build': "5.8.4-58902052", 'unreal_sound': True, 'renderer': "UNREAL"}
ASSET = {'id': 3, 'archive_path': "up/a.zip", 'archive_sha256': "ab" * 32, 'uproject_path': "S/S.uproject"}
SUBMISSION = {'id': 9, 'version': 2, 'status': "DISCOVERING", 'sound': True}


@pytest.fixture
def api(plugin, monkeypatch):
    """``(client, calls, answer)``: ``answer`` is what the next request returns; ``calls`` records ``(kind, args, kwargs)``."""
    module = plugin.core("api")
    base = plugin.core("client").PinnedClient
    calls, answer = [], []

    def call(self, *args, **kwargs):
        calls.append(("call", args, kwargs))
        return answer[0]

    def form(self, *args, **kwargs):
        calls.append(("form", args, kwargs))
        return answer[0]

    monkeypatch.setattr(base, "call", call)
    monkeypatch.setattr(base, "form", form)
    return module.UnrealClient("https://192.0.2.10:8080", "ab" * 32, "sbt_x"), calls, answer


def test_every_request_has_a_fixed_path_and_the_right_abort_rule(api):
    """UP-NET-1, UP-SND-4: the redeem is anonymous, ``unreal`` and not abortable; creates are not abortable."""
    client, calls, answer = api
    answer[:] = [{}]
    client.redeem("ABCD2345", "pc", "1.0.0", "5.8.4-58902052")
    kind, (method, path, body), kwargs = calls[-1]
    assert (method, path, kwargs) == ("POST", "/api/client-pairing/redeem/", {'auth': False, 'abortable': False})
    assert body == {'code': "ABCD2345", 'computer_name': "pc", 'client_kind': "unreal", 'client_version': "1.0.0",
                    'unreal_version': "5.8.4-58902052"}
    answer[:] = [PROJECT]
    client.create_project({'name': "P"})
    assert calls[-1][1][:2] == ("POST", "/api/projects/") and calls[-1][2] == {'abortable': False}
    answer[:] = [ASSET]
    client.create_asset([('project', PID)])
    assert calls[-1][0] == "form" and calls[-1][1] == ("/api/assets/", [('project', PID)])
    answer[:] = [SUBMISSION]
    client.create_submission({'asset': 3})
    assert calls[-1][1][:2] == ("POST", "/api/sequence-submissions/") and calls[-1][2] == {'abortable': False}
    answer[:] = [[ASSET]]
    client.assets(PID)
    assert calls[-1][1] == ("GET", f"/api/assets/?project={PID}")
    assert client.user_agent == "sethlans-unreal-plugin"


def test_the_rows_are_reduced_to_the_fields_used(api):
    """UP-SND-4: project, asset and submission answers give only the fields the send reads."""
    client, _calls, answer = api
    answer[:] = [[PROJECT]]
    assert client.projects() == [{'id': PID, 'name': "P", 'engine_build': "5.8.4-58902052", 'unreal_sound': True}]
    answer[:] = [{'sethlans_share': r"\\nas.example\sethlans"}]
    assert client.share_root() == r"\\nas.example\sethlans"
    answer[:] = [SUBMISSION]
    assert client.create_submission({}) == {'id': 9, 'version': 2, 'status': "DISCOVERING"}


@pytest.mark.parametrize("call, bad", [
    (lambda c: c.projects(), {'results': []}), (lambda c: c.projects(), [{'id': "x", 'name': "P", 'unreal_sound': True}]),
    (lambda c: c.projects(), [{**PROJECT, 'unreal_sound': "yes"}]), (lambda c: c.projects(), ["x"]),
    (lambda c: c.assets(PID), [{'id': True, **{k: v for k, v in ASSET.items() if k != 'id'}}]),
    (lambda c: c.assets(PID), [{k: v for k, v in ASSET.items() if k != 'archive_path'}]),
    (lambda c: c.create_asset([]), [ASSET]), (lambda c: c.create_submission({}), {'id': 1, 'status': "x"}),
    (lambda c: c.share_root(), {'sethlans_share': None}), (lambda c: c.me(), {'token_id': "1"}),
], ids=["not a list", "id not a uuid", "sound not a bool", "row not an object", "id is a bool", "missing field",
        "asset create not an object", "no version", "share not text", "token id not a number"])
def test_an_answer_that_is_not_understood_is_an_api_error(plugin, api, call, bad):
    """UP-NET-1: a list answer that is not a list, or a row without the fields used, is an ``ApiError`` with the fixed text."""
    client, _calls, answer = api
    answer[:] = [bad]
    with pytest.raises(plugin.core("errors").ApiError, match="The manager's answer was not understood."):
        call(client)


def test_a_project_id_that_is_not_a_uuid_is_never_put_in_a_path(plugin, api):
    """UP-NET-1: ids go into a path only as validated UUIDs."""
    client, calls, _answer = api
    with pytest.raises(plugin.core("errors").AddonError):
        client.assets("../../x")
    assert calls == []
