# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The pinned child against a live manager over TLS (UP-NET-1, UP-NET-6, UP-SND-1, UP-SND-4, test 20).

Real parts: the child process (started by ``child_proc.start``, run with this test's Python in place of Unreal's),
the pinned client, the shared store, and the live test manager of ``tests/integration/manager/_tls_manager`` (its
real views, serializers and database, a fresh self-signed certificate on 127.0.0.1).  Only the editor is missing:
the test writes the request lines the glue would.
"""
import hashlib
import json
import os
import sys

import pytest

from tests.integration.manager._tls_manager import serve
from tests.integration.manager.client_token_helpers import fresh_client_limiters  # noqa: F401 - the pairing limiters
from tests.integration.manager.unreal_helpers import SHARE, set_share
from workers.models import Asset, ClientKind, Project, SequenceSubmission
from workers.services import client_pairing

ENROLLMENT_KEY = "4F9XK2PBQ7M3N8RT"
BUILD = "5.8.4-58902052"
WAIT = 60
pytestmark = pytest.mark.usefixtures("fresh_client_limiters")


@pytest.fixture
def manager(transactional_db, client_home, monkeypatch, tmp_path):
    with serve(tmp_path, monkeypatch, ENROLLMENT_KEY) as served:
        set_share(SHARE)
        yield served


@pytest.fixture
def world(manager, plugin, tmp_path, client_home):
    project = tmp_path / "proj" / "Shot"
    for rel, data in {"Shot.uproject": b"{}", "Content/Maps/Main.umap": b"map", "Saved/Logs/x.log": b"log"}.items():
        (project / rel).parent.mkdir(parents=True, exist_ok=True)
        (project / rel).write_bytes(data)
    share = tmp_path / "share"
    share.mkdir()
    store = client_home / "AppData" / "Local" / "Sethlans" / "unreal-plugin"
    store.mkdir(parents=True, mode=0o700)

    class World:
        url = manager.base_url[:-len("/api/")]
        fingerprint = manager.fingerprint
        project_dir, share_folder, store_folder = project, share, store

        def run(self, action, **values):
            """The final status of one child action started as the editor starts it."""
            module = plugin.core("child_proc")
            request = {'action': action, 'project_dir': str(project), 'store_folder': str(store), 'values': values}
            module.start(request, str(plugin.root), str(store), python=sys.executable)
            proc = module._registry.proc
            try:
                proc.wait(WAIT)
                status = module.poll()
            finally:  # only this test's own child is ever stopped
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(WAIT)
                    module._registry = None
            assert status is not None and not module.is_running()
            return status

    return World()


def _job(index, mode, audio):
    return {'index': index, 'name': f"Cine{index}", 'enabled': True, 'map_path': "/Game/Maps/Main.Main",
            'sequence_path': f"/Game/Seq/S{index}.S{index}", 'config_mode': mode, 'preset_path': "/Game/Presets/P.P",
            'has_audio_output': audio, 'graph_problem': ""}


def _pair(world, admin_user):
    """First contact, then the redeem with a code from the manager, as the Connection dialog does."""
    first = world.run("fingerprint", manager_url=world.url)
    assert (first['state'], first['result']['fingerprint']) == ("done", world.fingerprint)
    code, _expires = client_pairing.create_code(admin_user, ClientKind.UNREAL)
    return world.run("redeem", manager_url=world.url, fingerprint=world.fingerprint, code=code, client_version="0.0.0",
                     unreal_version=BUILD)


def test_pair_refresh_and_send_a_zip_to_a_live_manager(world, admin_user):
    """UP-NET-1, UP-NET-6, UP-SND-4: fingerprint, redeem, refresh, then a zip-mode send of two jobs creates the project,
    the asset and two submissions; the share root and the asset's fields are the manager's own."""
    paired = _pair(world, admin_user)
    assert paired['state'] == "done" and paired['result']['username'] == admin_user.username
    stored = (world.store_folder / "connection.json").read_text("utf-8")
    assert json.loads(stored)['fingerprint'] == world.fingerprint and "sbt_" in stored
    assert "sbt_" not in json.dumps(paired) and paired['error'] == ""

    refreshed = world.run("refresh")
    assert refreshed['state'] == "done" and refreshed['result']['projects'] == []
    assert refreshed['result']['share_root'] == SHARE

    sent = world.run(
        "send", project_mode="new", project_name="Web Series", project_id="", engine_build=BUILD, archive_mode="zip",
        existing_zip="", share_folder=str(world.share_folder), upload_folder="sethlans-uploads", open_stem="Shot",
        plugin_roots=[], jobs=[_job(0, "preset", True), _job(1, "graph", False)])
    assert (sent['state'], sent['error']) == ("done", "")

    project = Project.objects.get()
    assert (project.name, project.renderer, project.engine_build) == ("Web Series", "UNREAL", BUILD)
    [name] = os.listdir(world.share_folder / "sethlans-uploads")
    asset = Asset.objects.get()
    assert asset.source_type == "shared_project" and asset.project_id == project.pk
    assert asset.archive_path == f"sethlans-uploads/{name}" and asset.uproject_path == "Shot/Shot.uproject"
    assert asset.archive_sha256 == hashlib.sha256((world.share_folder / "sethlans-uploads" / name).read_bytes()).hexdigest()
    rows = list(SequenceSubmission.objects.order_by('pk'))
    assert [(row.sequence, row.sound, row.map, row.preset) for row in rows] == [
        ("/Game/Seq/S1.S1", False, "/Game/Maps/Main.Main", "/Game/Presets/P.P"),
        ("/Game/Seq/S0.S0", True, "/Game/Maps/Main.Main", "/Game/Presets/P.P")]
    result = sent['result']
    assert result['project']['id'] == str(project.pk) and result['sound_before'] is True
    assert result['sound_after'] is True and len(result['lines']) == 3
    assert sorted(os.listdir(world.share_folder / "sethlans-uploads")) == [name]

    again = world.run("refresh")['result']['projects']
    assert [(row['name'], row['unreal_sound']) for row in again] == [("Web Series", True)]


def test_a_revoked_token_is_a_failed_status_and_the_stored_token_is_removed(world, admin_user, manager):
    """BA-NET-8, UP-SND-7: a 401 (the manager revoked this computer) ends ``failed`` with the reconnect text; the
    token is removed from the store and the address and fingerprint stay."""
    assert _pair(world, admin_user)['state'] == "done"
    from workers.models import ClientToken
    ClientToken.objects.all().delete()
    failed = world.run("refresh")
    assert failed['state'] == "failed" and failed['error'].startswith("This computer was disconnected by the manager")
    kept = json.loads((world.store_folder / "connection.json").read_text("utf-8"))
    assert kept['token'] is None and kept['manager_url'] == world.url


def test_a_wrong_pin_fails_with_the_changed_certificate_text(world, admin_user):
    """UP-NET-1 (BA-NET-4): a child pinned to another certificate fails with the changed-certificate text; no token."""
    code, _expires = client_pairing.create_code(admin_user, ClientKind.UNREAL)
    failed = world.run("redeem", manager_url=world.url, fingerprint="0" * 64, code=code, client_version="0.0.0",
                       unreal_version=BUILD)
    assert failed['state'] == "failed" and "certificate changed" in failed['error']
    assert not (world.store_folder / "connection.json").exists()
