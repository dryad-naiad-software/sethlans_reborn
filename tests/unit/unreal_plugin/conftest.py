# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
import json
import os
import sys

import pytest

from tests._unreal_plugin_tree import plugin_package
from tests._unreal_system import windows_unreal_rules  # noqa: F401 (autouse, #749)
from tests.unit.unreal_plugin._plugin_zip_fakes import install
from tests.unit.unreal_plugin._child_fakes import FakePopen
from tests.unit.unreal_plugin._child_world import TOKEN, FakeClient, Setup
from tests.unit.unreal_plugin._preflight_world import World


@pytest.fixture
def world(monkeypatch, tmp_path):
    """A plugin source copy, pins and a cache folder under ``tmp_path``, nothing fetched yet."""
    return install(monkeypatch, tmp_path)


@pytest.fixture
def plugin(tmp_path):
    """The plugin's ``sethlans_unreal`` imported from a copy of ``Content/Python/`` and the shared modules in
    ``tmp_path`` (as the assembly lays it out); removed from ``sys.modules`` and ``sys.path`` afterwards."""
    with plugin_package(tmp_path) as package:
        yield package


@pytest.fixture
def farm(plugin, tmp_path):
    """One clean pre-flight world (editor facts, plan, connection, settings) to change one field of."""
    return World(plugin, tmp_path)


@pytest.fixture
def send_world(plugin, tmp_path, client_home, monkeypatch):
    """A send's world: a real context and status file, a small project, an empty share folder, a stored connection
    and a scripted client in place of the pinned one."""
    child_status = plugin.core("child_status")
    work, project, share = tmp_path / "work", tmp_path / "Shot", tmp_path / "share"
    for folder in (work, share, project / "Content"):
        folder.mkdir(parents=True)
    (project / "Shot.uproject").write_bytes(b"{}")
    (project / "Content" / "a.txt").write_bytes(b"hello " * 100)
    store_folder = client_home / "AppData" / "Local" / "Sethlans" / "unreal-plugin"
    store_folder.mkdir(parents=True, mode=0o700)
    connection = plugin.core("store").Connection("https://192.0.2.10:8080", "ab" * 32, TOKEN, 1, "artist", "pc")
    client = FakeClient()
    monkeypatch.setattr(plugin.core("send"), "connect", lambda ctx: (client, connection))
    ctx = child_status.Context(child_status.StatusWriter(str(work)), str(project), str(store_folder))
    return Setup(plugin, ctx, client, project, share, store_folder)


@pytest.fixture
def proc(plugin, client_home, tmp_path):
    """``start()`` for a request; the module is left with no running child afterwards."""
    FakePopen.made = []
    module = plugin.core("child_proc")
    folder = client_home / "AppData" / "Local" / "Sethlans" / "unreal-plugin"
    folder.mkdir(parents=True, mode=0o700)
    share = tmp_path / "share"
    (share / "up").mkdir(parents=True)

    class Harness:
        mod, store, share_folder = module, folder, share
        python = sys.executable

        def start(self, **values):
            request = {'action': "send", 'project_dir': str(tmp_path / "Shot"), 'store_folder': str(folder),
                       'values': {'share_folder': str(share), 'upload_folder': "up", **values}}
            module.start(request, str(plugin.root), str(folder), python=sys.executable, popen=FakePopen)
            return FakePopen.made[-1], module._registry

        def write_status(self, entry, **fields):
            status = {'seq': 1, 'state': "running", 'stage': "", 'text': "", 'done_bytes': 0, 'total_bytes': 0,
                      'findings': [], 'result': None, 'error': "", 'partial_path': "", **fields}
            with open(os.path.join(entry.work, "status.json"), "w", encoding="utf-8") as handle:
                handle.write(json.dumps(status))

    yield Harness()
    module._registry = None


@pytest.fixture
def ue(monkeypatch):
    """A stub ``unreal`` in ``sys.modules`` (names from the verified list only); ``ue.state`` is what the glue
    reads and logs.  Request it before ``plugin``'s modules are imported."""
    from tests.unit.unreal_plugin import _glue_stub
    state = _glue_stub.State()
    module = _glue_stub.make_unreal(state)
    module.state = state
    monkeypatch.setitem(sys.modules, "unreal", module)
    return module
