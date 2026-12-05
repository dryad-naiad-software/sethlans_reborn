# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python parts of the Blender add-on probe (Blender add-on spec, chunk 0).

``tools/blender_addon_probe/report.py`` turns a probe report into one answer
per "Not verified" item, ``blender_run.scratch_env`` keeps every Blender run
away from the user's real folders, and the committed fixtures in
``tests/assets/blender_addon/`` pass the fixture privacy rule.
"""

import argparse
import importlib.util
import os
import socket
from pathlib import Path

import pytest

from tests._zstd_support import needs_zstd
from tools.blender_addon_probe import blender_run, report, run_probe

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "assets" / "blender_addon"
SCENES = ROOT / "tests" / "assets" / "scenes"


def _pack(disk_caches, paths_before, paths_after, files=(), pack_error=None):
    after = {"files": list(files), "paths": [{"path": p, "blender_own": False} for p in paths_after],
             "disk_caches": disk_caches}
    return {"pack_all": {"error": pack_error}, "disk_caches": disk_caches,
            "before": {"files": list(files), "paths": [{"path": p, "blender_own": False} for p in paths_before]},
            "after_pack_all": after, "after_pack_libraries": after}


DISK_PC = {"kind": "point_cache", "use_disk_cache": True, "use_external": False, "filepath": ""}
FLUID = {"kind": "fluid", "cache_directory": "//fluidcache\\"}
GN = {"kind": "gn_bake", "bake_directory": "//gnbake/", "bakes": [{"bake_target": "PACKED", "directory": ""}]}
IMAGES = [
    {"kind": "image", "source": "FILE", "packed": True, "library": None, "exists": True},
    {"kind": "image", "source": "FILE", "packed": False, "library": None, "exists": False},
    {"kind": "image", "source": "FILE", "packed": False, "library": "props.blend", "exists": True},
    {"kind": "library", "packed": True, "library": None},
]


def _report():
    """A probe report holding the keys every answer reads (values from a real 4.5 run, shortened)."""
    return {
        "api": {
            "version": [4, 5, 17],
            "tls_env": {"python": "3.11.15", "openssl": "OpenSSL 3.1.8"},
            "tls": {"by_ip": {"status": 200, "tls": "TLSv1.3"}, "by_name": {"error": "OSError: refused"},
                    "wrong_pin": {"sent": False}},
            "tls_target": {"requests_reached": 1},
            "names": {"func UILayout.progress": {"ok": True, "missing": [], "params": ["text", "factor", "type"]},
                      "rna NodesModifierBake": {"ok": False, "missing": ["bake_target"]}},
            "versioned_names": {"rna Scene": {"missing": ["compositing_node_group"]}},
            "engines": {"CYCLES": True, "BLENDER_EEVEE": False},
            "cycles": {"feature_set": True},
            "image_formats": {"media_type_present": False,
                              "MULTI_LAYER_IMAGE": {"set_OPEN_EXR_MULTILAYER": "OPEN_EXR_MULTILAYER"}},
            "skip_save": {
                "script_call": {"second_call_saw": {"code": "", "plain": ""}},
                "ui_path_call": {"second_call_saw": {"code": "", "plain": "KEEP"},
                                 "last_properties": {"code": "", "plain": "KEEP"},
                                 "operator_history": [{"code": "SECRET", "plain": "KEEP"}]}},
            "child": {"binary_path": "/opt/blender/blender", "ok": True},
        },
        "cli_flags": {"--offline-mode": True, "--enable-event-simulate": False},
        "exit_codes": {"exit_code_before_python": 3, "exit_code_after_python": 0},
        "extension": {"validate_exit": 0, "install_exit": 0, "installed": {
            "enabled": True, "addon_package": "bl_ext.user_default.sethlans",
            "path_user_addon": {"path": "/x/sethlans"}, "glue_package": "bl_ext.user_default.sethlans.glue",
            "path_user_glue": {"error": "ValueError: 4 components"},
            "prefs_with_addon_package": True, "prefs_with_glue_package": False}},
        "pack": {
            "mixed": _pack([DISK_PC], ["", "/p/wood.png"], ["", "/p/wood.png"], IMAGES, pack_error="missing"),
            "extras": _pack([FLUID, GN], ["/p/fluidcache/", "/p/gnbake/"], ["/p/fluidcache/"]),
            "brush45": _pack([], ["/b/datafiles/assets/brushes/x.blend"], []),
        },
        "extras": {"gn_bake_files": ["1/meta/1.json", "1/blobs/1.blob"], "gn_bake_vertices": {"baked": 441, "live": 25}},
        "open": {"mixed": {"render": {"pixels": {"8,16": [255, 0, 0]}}}, "extras": {"gn_vertices": {"GNBake": 441}}},
        "open_newer": {"saved_with": "5.3.0", "exit": 0, "render": {"pixels": {"8,16": [255, 0, 0]}},
                       "scenes": [{"name": "NoCam", "engine": "BLENDER_EEVEE_NEXT"}],
                       "eevee_render": {"skipped": "GPU render not asked for (CPU only)"},
                       "warnings": ["Read blend: x", "Error: Engine 'BLENDER_EEVEE' not available for scene 'NoCam'"]},
        "ui": {"item15_switched_to": "NoCam", "item15_is_dirty_after_switch": False,
               "item15_background_child_scene": "Main"},
    }


@pytest.mark.parametrize("item, expected", [
    ("1", "by name: OSError: refused"),
    ("2", "rna NodesModifierBake: bake_target"),
    ("3", "media_type absent; multilayer reads OPEN_EXR_MULTILAYER"),
    ("4", "image/FILE/missing not packed"),
    ("4", "GN bake: 2 files written; packed; opened alone: 441 vertices (the bake)"),
    ("5", "point cache (disk) listed as '' -> listed as ''; fluid cache listed -> listed; GN bake listed -> not listed"),
    ("8", "enabled in --factory-startup: True"),
    ("11", "progress(text,factor,type)"),
    ("12", "UI-path call (undo=True): 2nd call saw {'code': '', 'plain': 'KEEP'}"),
    ("13", "exits 3 with --python-exit-code before --python, 0 after"),
    ("14", "prefs found by add-on name True, by glue name False"),
    ("15", "switched the window to NoCam: is_dirty False; a background child loads Main"),
    ("18", "engines read NoCam=BLENDER_EEVEE_NEXT; engine messages: Error: Engine 'BLENDER_EEVEE' not available"),
])
def test_answers_read_each_item(item, expected):
    """Chunk 0 report: each "Not verified" item gets its answer line from the probe report."""
    assert expected in report.answers(_report())[item]


def test_answers_survive_missing_data():
    """Chunk 0 report: a step that wrote no result gives "no data" lines, never an exception."""
    out = report.answers({"api": {"error": "no result (exit 3)", "version": [4, 2, 23]}})
    assert set(out) == set(report.ITEMS)
    assert out["1"].startswith("no data")
    assert out["6"] == "not run (windowed step)"


def test_gn_bake_is_not_asked_before_4_3():
    """Chunk 0 item 4: Blender 4.2 cannot pack a Geometry Nodes bake, so its answer says n/a."""
    assert report.gn_bake({"api": {"version": [4, 2, 23]}}) == "n/a (bake packing came with 4.3)"


def test_table_has_a_column_per_report():
    """Chunk 0 report: the summary lays each build's answers side by side, ``|`` escaped."""
    rows = report.table([{"label": "a 4.2", "answers": {"1": "x|y"}}, {"label": "b 5.3", "answers": {}}])
    lines = rows.splitlines()
    assert lines[0] == "| Item | a 4.2 | b 5.3 |"
    assert lines[2] == "| 1 | x/y |  |"
    assert len(lines) == 2 + len(report.ITEMS)


@pytest.mark.parametrize("cache, listed, expected", [
    (DISK_PC, ["/p/blendcache_mixed/"], "listed"),
    (DISK_PC, ["", "/p/tex.png"], "listed as ''"),
    ({"kind": "point_cache", "use_disk_cache": False, "use_external": True, "filepath": "//extcache/"},
     ["/p/tex.png"], "not listed"),
])
def test_cache_listed(cache, listed, expected):
    """Chunk 0 item 5: a disk cache is found in ``blend_paths`` by its folder, or as the empty path 4.x gives."""
    assert report.cache_listed(cache, listed) == expected


def test_redact_replaces_the_machine_folders(tmp_path):
    """Chunk 0 reports: no folder of the probing machine lands in a report or its summary line."""
    work = tmp_path / "work"
    build = work / "4.5" / "blender-4.5"
    raw = {
        "binary_path": str(build / "blender"),
        "warnings": ["Error: cannot read '%s/x.blend'" % work.as_posix().upper()],
        "count": 2,
        "other": "C:/elsewhere/y",
    }
    out = report.redact(raw, {"<work>": work, "<blender>": build})
    assert out == {"binary_path": "<blender>" + os.sep + "blender", "warnings": ["Error: cannot read '<work>/x.blend'"],
                   "count": 2, "other": "C:/elsewhere/y"}


def test_relative_path_arguments_become_absolute(tmp_path, monkeypatch):
    """PR #440 CI: relative --caddy path with Popen cwd; every path argument is made absolute first."""
    monkeypatch.chdir(tmp_path)
    args = argparse.Namespace(caddy=Path(".venv-build/caddy/caddy"), blender=[Path("b/blender")],
                              work=Path("temp/w"), out=Path("temp/o"))
    run_probe.absolute_paths(args)
    assert args.caddy == tmp_path / ".venv-build" / "caddy" / "caddy"
    assert args.blender == [tmp_path / "b" / "blender"]
    assert (args.work, args.out) == (tmp_path / "temp" / "w", tmp_path / "temp" / "o")


def test_scratch_env_moves_every_user_folder(tmp_path):
    """Chunk 0 isolation: Blender's user folder and every home folder of a probe run lie in the scratch folder."""
    env = blender_run.scratch_env(tmp_path, base={"PATH": "/bin", "APPDATA": "C:/real", "HOME": "/real"})
    moved = ("BLENDER_USER_RESOURCES",) + blender_run.HOME_VARS
    assert all(Path(env[name]).is_relative_to(tmp_path.resolve()) for name in moved)
    assert all(Path(env[name]).is_dir() for name in moved)
    assert env["PATH"] == "/bin"


def test_scratch_env_drops_blender_folder_overrides(tmp_path):
    """Chunk 0 isolation (also the add-on test runner): no inherited BLENDER_USER_*/BLENDER_SYSTEM_* reaches Blender."""
    base = {"PATH": "/bin", "BLENDER_USER_EXTENSIONS": "/real/ext", "BLENDER_USER_CONFIG": "/real/config",
            "BLENDER_SYSTEM_SCRIPTS": "/real/scripts", "BLENDER_USER_RESOURCES": "/real"}
    env = blender_run.scratch_env(tmp_path, base=base)
    assert [name for name in env if name.startswith("BLENDER_")] == ["BLENDER_USER_RESOURCES"]
    assert Path(env["BLENDER_USER_RESOURCES"]).is_relative_to(tmp_path.resolve())


def _privacy_module():
    spec = importlib.util.spec_from_file_location("fixture_privacy",
                                                  ROOT / "tests" / "assets" / "scenes" / "fixture_privacy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("text, refused", [
    (b"//../../../../Desktop/", True),
    (b"x\\..\\lib\x00", True),
    (b"c/DOCUMENTS/a", True),
    (b"/appdata\x00", True),
    (b"//lib/props.blend\x00desktop_icon", False),
])
def test_privacy_refuses_climbing_paths_and_home_folders(text, refused):
    """Chunk 0 fixture rule: a path climbing with ``/..`` or a home folder's name is private text."""
    privacy = _privacy_module()
    privacy.configure(FIXTURES, names=())
    assert bool(privacy.problems(b"BLENDER-v405" + text)) is refused


def test_privacy_without_names_ignores_the_local_host_name(monkeypatch):
    """Chunk 0 fixture rule: ``names=()`` checks committed fixtures without this computer's names.

    "Emission" is a node socket name Blender stores in the fixtures; as a host
    name it would fail every fixture when the local names were searched.
    """
    privacy = _privacy_module()
    monkeypatch.setattr(socket, "gethostname", lambda: "Emission")
    data = (FIXTURES / "tex" / "red.png").read_bytes() + b"Emission"
    privacy.configure(FIXTURES)
    assert "emission" in privacy.problems(data)
    privacy.configure(FIXTURES, names=())
    assert privacy.problems(data) == []


@needs_zstd
@pytest.mark.parametrize("folder", [FIXTURES, SCENES], ids=["blender_addon", "scenes"])
def test_committed_fixtures_hold_no_private_text(folder):
    """Chunk 0 fixture rule: no committed fixture holds the checkout path or a climbing or home-folder path."""
    privacy = _privacy_module()
    privacy.configure(folder, names=())
    files = sorted(p for p in folder.rglob("*") if p.suffix in (".blend", ".png", ".bphys", ".zip"))
    assert files
    bad = {}
    for path in files:
        try:
            privacy.check_file(path)
        except RuntimeError as exc:
            bad[path.name] = str(exc)
    assert bad == {}
