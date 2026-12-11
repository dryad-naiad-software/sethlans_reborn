# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/actions.py``: the child's short actions (UP-NET-1, UP-NET-6, UP-PF-E10, UP-PF-N3)."""
import os
import threading

import pytest

from tests import _unreal_zip_cases

from tests.unit.unreal_plugin._child_world import FakeClient, job_dict

WAIT = 10


@pytest.fixture
def world(send_world, plugin, monkeypatch):
    """The send world with the connection stored for real and ``connect`` giving the scripted client."""
    store = plugin.core("store")
    connection = store.Connection("https://192.0.2.10:8080", "ab" * 32, "sbt_" + "t" * 43, 1, "artist", "My PC")
    store.save(str(send_world.store), connection)
    monkeypatch.setattr(plugin.core("actions"), "connect", lambda ctx: (send_world.client, connection))
    return send_world


def test_refresh_reads_the_connection_the_share_and_the_projects_sorted_by_name(world):
    """UP-SND-1 (``refresh``): the editor opens its dialog from this result."""
    world.client.row = lambda name="b", pid="x": FakeClient.row(world.client, name, pid)
    world.client.projects = lambda: [world.client.row("beta"), world.client.row("Alpha")]
    result = world.plugin.core("actions").refresh(world.ctx, {})
    assert [project['name'] for project in result['projects']] == ["Alpha", "beta"]
    assert (result['username'], result['computer_name'], result['manager_url']) == (
        "artist", "pc", "https://192.0.2.10:8080")
    assert result['share_root'] == world.client.root and result['addon_version'] == "0.0.0"


def test_disconnect_revokes_the_token_and_deletes_the_store(world):
    """BA-NET-7, UP-NET-1: ``DELETE me`` then the file is deleted."""
    world.client.forget_me = lambda: None
    assert world.plugin.core("actions").disconnect(world.ctx, {}) == {'revoked': True}
    assert world.plugin.core("store").load(str(world.store)) is None
    assert world.ctx.forget_token_on_401 is False


def test_disconnect_deletes_the_store_even_when_the_manager_cannot_be_reached(world):
    """BA-NET-7: the file goes anyway; the text names the Connect Unreal page."""
    errors = world.plugin.core("errors")

    def refuse():
        raise errors.NetworkError("down")

    world.client.forget_me = refuse
    with pytest.raises(errors.AddonError, match="Revoke 'My PC' on the Connect Unreal page."):
        world.plugin.core("actions").disconnect(world.ctx, {})
    assert world.plugin.core("store").load(str(world.store)) is None


@pytest.mark.parametrize("changes, text", [
    ({'code': "ILOU2345"}, "never contains I, L, O or U"),
    ({'code': "ABC"}, "8-character code from the manager's Connect Unreal"),
    ({'manager_url': "http://192.0.2.10"}, "Enter the manager's address"), ({'fingerprint': "zz"}, "not understood"),
])
def test_a_redeem_with_a_bad_value_stops_before_any_request(world, changes, text):
    """UP-NET-6: the address, the fingerprint and the code are checked first; nothing is sent."""
    values = {'manager_url': "https://192.0.2.10:8080", 'fingerprint': "ab" * 32, 'code': "ABCD2345",
              'client_version': "0.0.0", 'unreal_version': "5.8.4-58902052", **changes}
    with pytest.raises(world.plugin.core("errors").AddonError, match=text):
        world.plugin.core("actions").redeem(world.ctx, values)
    assert world.client.log == []


def test_the_fingerprint_action_returns_the_checked_address_and_the_certificate_hash(world, monkeypatch):
    """BA-NET-3: first contact; the address is normalised."""
    monkeypatch.setattr(world.plugin.core("tls_client"), "fetch_fingerprint", lambda host, port, **kw: f"{host}{port}")
    result = world.plugin.core("actions").fingerprint(world.ctx, {'manager_url': "https://192.0.2.10"})
    assert result == {'manager_url': "https://192.0.2.10:8080", 'fingerprint': "192.0.2.108080"}


def test_a_share_folder_that_does_not_answer_in_time_is_e10(world):
    """UP-PF-E10: not a folder, empty, or no answer within the time (a ``stat`` that never returns) gives the error."""
    actions = world.plugin.core("actions")
    release = threading.Event()
    assert actions.share_finding(str(world.share)) == []
    assert actions.share_finding("")[0].code == "UP-PF-E10"
    assert actions.share_finding(str(world.share / "a.txt"))[0].code == "UP-PF-E10"

    def hung(path):
        release.wait(WAIT)
        return os.stat(path)

    assert actions.share_finding(str(world.share), timeout=0, stat_call=hung)[0].code == "UP-PF-E10"
    release.set()


def test_a_zip_scan_lists_what_is_left_out_and_the_hidden_items(world):
    """UP-PF-N3: the skipped folders, the hidden items at the top and a version-control folder below it, as notes."""
    for folder in ("Saved", "Plugins/P/.git"):
        (world.project / folder).mkdir(parents=True)
        (world.project / folder / "f.txt").write_bytes(b"x")
    (world.project / ".hidden").write_bytes(b"x")
    result = world.plugin.core("actions").scan(world.ctx, {
        'archive_mode': "zip", 'share_folder': str(world.share), 'plugin_roots': []})
    notes = {each[2][:20]: each[3] for each in world.ctx.writer.status['findings'] if each[1] == "UP-PF-N3"}
    assert sorted(notes.values()) == [[".hidden"], ["Plugins/P/.git"], ["Saved"]]
    assert result['file_count'] == 4 and [each[0] for each in world.ctx.writer.status['findings']] == ["note"] * 3


def test_an_existing_zip_scan_checks_the_zip_for_the_jobs(world):
    """UP-ZIP-5 in ``scan``: the zip's own findings (here a missing package) and its note come back as findings."""
    spec = _unreal_zip_cases
    path = world.share / "old.zip"
    path.write_bytes(spec.real_zip([spec.Spec("Shot/Shot.uproject")]))
    result = world.plugin.core("actions").scan(world.ctx, {
        'archive_mode': "existing", 'share_folder': str(world.share), 'existing_zip': str(path), 'open_stem': "Shot",
        'jobs': [job_dict(0)]})
    codes = [each[1] for each in world.ctx.writer.status['findings']]
    assert result == {'uproject_path': "Shot/Shot.uproject"} and codes.count("UP-ZIP-E9") == 3 and "UP-PF-N2" in codes


def test_scan_without_a_saved_share_folder_gives_e10_and_does_not_open_the_zip(world):
    """UP-PF-E10: nothing is read from a share that is not saved."""
    world.plugin.core("actions").scan(world.ctx, {
        'archive_mode': "existing", 'share_folder': "", 'existing_zip': "x.zip", 'open_stem': "Shot", 'jobs': []})
    assert [each[1] for each in world.ctx.writer.status['findings']] == ["UP-PF-E10"]


def test_a_probe_stops_on_cancel(world):
    """UP-PF-E10 (L6): the reachability wait ends with ``Cancelled`` once cancel is set (in 0.1 s slices)."""
    actions, release = world.plugin.core("actions"), threading.Event()

    def hung(path):
        release.wait(WAIT)
        return os.stat(path)

    world.ctx.cancel()
    with pytest.raises(world.plugin.core("errors").Cancelled):
        actions.folder_reachable(str(world.share), timeout=60, stat_call=hung, cancel=world.ctx.cancel_event)
    release.set()


def test_a_scan_error_from_the_file_system_is_a_fixed_text_without_a_path(world, monkeypatch):
    """UP-ZIP-2 (security): ``scan`` maps ``OSError`` to the fixed texts, as ``send`` does."""
    secret = str(world.project)

    def refuse(*args, **kwargs):
        raise PermissionError(13, "Access is denied", secret)

    monkeypatch.setattr(world.plugin.core("project_walk"), "walk", refuse)
    with pytest.raises(world.plugin.core("errors").AddonError) as caught:
        world.plugin.core("actions").scan(world.ctx, {
            'archive_mode': "zip", 'share_folder': str(world.share), 'plugin_roots': []})
    assert "no permission" in caught.value.text and secret not in caught.value.text


def test_scan_deletes_the_stale_parts_of_a_share_that_answered_and_send_does_too(world):
    """UP-SND-3 (M2): ``scan`` clears the share's remembered ``.part`` files once the share is reachable; an unreachable
    share (E10) clears nothing."""
    (world.share / "up").mkdir()
    part = world.share / "up" / "a.zip.part"
    part.write_bytes(b"x")
    cleanup = world.plugin.core("child_cleanup")
    cleanup.add_stale(str(world.store), str(world.project), str(part), str(world.share), "up")
    actions = world.plugin.core("actions")
    values = {'archive_mode': "zip", 'share_folder': str(world.share / "missing"), 'plugin_roots': []}
    actions.scan(world.ctx, values)
    assert part.exists()
    actions.scan(world.ctx, {**values, 'share_folder': str(world.share)})
    assert not part.exists()
    part.write_bytes(b"x")
    cleanup.add_stale(str(world.store), str(world.project), str(part), str(world.share), "up")
    actions.clear_stale(world.ctx, str(world.share))
    assert not part.exists()


def test_a_code_is_kept_out_of_error_texts_only_once_it_is_a_code(world):
    """Redaction: the raw value is added to the secrets after ``normalize_code`` accepts it, not before."""
    values = {'manager_url': "https://192.0.2.10:8080", 'fingerprint': "ab" * 32, 'code': "no",
              'client_version': "0.0.0", 'unreal_version': "5.8.4-58902052"}
    with pytest.raises(world.plugin.core("errors").AddonError):
        world.plugin.core("actions").redeem(world.ctx, values)
    assert "no" not in world.ctx.secrets and world.ctx.secrets == ["ab" * 32]
