# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#722: the worker bundle ships, as files, the scripts the worker hands to Blender and Unreal.

What counts as such a script, and what cannot be found, is said in ``tools/_worker_script_files.py``.
The spec is run (without PyInstaller) up to ``Analysis``, so its real ``datas`` are checked, not its text.
"""
from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from tools import _worker_script_files as scripts

from .conftest import ALL_SPECS, REPO_ROOT, SPEC_DIR

DETECT_GPUS = "sethlans_worker_agent/utils/detect_gpus.py"
PREPARE_QUEUE = "sethlans_worker_agent/unreal_executor/ue_scripts/sethlans_prepare_queue.py"


class _AnalysisReached(Exception):
    pass


def _worker_analysis(monkeypatch, missing: str = "") -> dict:
    """What worker.spec gives ``Analysis``; ``missing`` names a file that is then not there."""
    seen = {}

    def analysis(*_args, **kwargs):
        seen.update(kwargs)
        raise _AnalysisReached

    is_file = Path.is_file
    # The fetched Caddy is no part of a source checkout; nothing here reads it.
    monkeypatch.setattr(Path, "is_file", lambda self: self.name != missing and (
        self.name in ("caddy", "caddy.exe") or is_file(self)))
    monkeypatch.setitem(sys.modules, "PyInstaller.utils.hooks", SimpleNamespace(
        collect_submodules=lambda *_a, **_k: []))  # all the spec uses (#747)
    monkeypatch.setattr(sys, "path", list(sys.path))  # the spec adds its own folder
    spec = ALL_SPECS["worker"]
    code = compile(spec.read_text(encoding="utf-8"), str(spec), "exec")
    with pytest.raises(_AnalysisReached):
        exec(code, {"SPECPATH": str(SPEC_DIR), "Analysis": analysis})
    return seen


def _worker_datas(monkeypatch, missing: str = "") -> list:
    return _worker_analysis(monkeypatch, missing)["datas"]


def _write(root: Path, files: dict) -> Path:
    for name, text in files.items():
        path = root / "sethlans_worker_agent" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_worker_spec_ships_every_script_where_the_worker_looks_for_it(monkeypatch):
    """#722: each script is a ``datas`` entry whose destination is its own folder in the package."""
    shipped = {(Path(source).resolve(), PurePosixPath(folder)) for source, folder in _worker_datas(monkeypatch)}
    found = scripts.handed_over_scripts()
    assert {DETECT_GPUS, PREPARE_QUEUE} <= set(found)  # the search itself still works on the real worker
    assert [rel for rel in found
            if ((scripts.WORKER_DIR / rel).resolve(), PurePosixPath(rel).parent) not in shipped] == []


def test_worker_spec_stops_the_build_without_the_card_detection_script(monkeypatch):
    """#722: a missing script stops the build, as for the Unreal scripts."""
    with pytest.raises(SystemExit, match="detect_gpus.py"):
        _worker_datas(monkeypatch, missing="detect_gpus.py")


def test_the_worker_brings_the_time_zone_data(monkeypatch):
    """#888: Windows has none of its own, and nothing imports the package, so no search finds it."""
    assert "tzdata" in _worker_analysis(monkeypatch)["hiddenimports"]
    pins = [next(line for line in (REPO_ROOT / part / "requirements.txt").read_text(encoding="utf-8").splitlines()
                 if line.startswith("tzdata")) for part in ("worker", "manager")]
    assert pins[0] == pins[1]


@pytest.mark.parametrize("files, expected", [
    ({"a.py": "def f():\n    import bpy.types\n"}, ["a.py"]),
    ({"a.py": "from unreal import Name\n"}, ["a.py"]),
    ({"host/a.py": ""}, ["host/a.py"]),
    ({"a.py": "", "b/__init__.py": "", "b/c.py": "P = 'a.py'\n"}, ["a.py"]),
    ({"a.py": "", "b/__init__.py": "", "b/a.py": "", "c.py": "P = 'b\\\\a.py'\n"}, ["b/a.py"]),
    ({"a.py": "from . import b\n", "b.py": "'''Tells a.py what to do.'''\nN = 'ba.py'\n"}, []),
], ids=["bpy", "unreal", "no package", "named elsewhere", "named with its folder", "plain modules"])
def test_a_script_is_found_by_what_it_is_or_by_its_name(tmp_path, files, expected):
    """#722: whichever module builds the path, the script is found; an ordinary module is not one."""
    worker = _write(tmp_path, {"__init__.py": "", **files})
    assert scripts.handed_over_scripts(worker) == [f"sethlans_worker_agent/{name}" for name in expected]


def test_a_script_named_with_a_leading_slash_is_found(tmp_path):
    """#738: ``folder + '/a.py'`` hands over ``a.py``; a name that only ends the same is still another file."""
    worker = _write(tmp_path, {"__init__.py": "", "a.py": "", "ba.py": "", "c.py": "P = f'{d}/a.py'\n"})
    assert scripts.handed_over_scripts(worker) == ["sethlans_worker_agent/a.py"]


def test_bundle_problems_name_a_script_missing_from_the_built_worker(tmp_path):
    """#722: the installer smoke passes a bundle with the script and fails one without it."""
    worker = _write(tmp_path / "src", {"__init__.py": "", "a.py": "import bpy\n"})
    bundle = tmp_path / "bin" / "worker"
    script = bundle / "_internal" / "sethlans_worker_agent" / "a.py"
    assert scripts.bundle_problems(bundle, worker) == [f"{script} is missing"]
    _write(bundle / "_internal", {"a.py": ""})
    assert scripts.bundle_problems(bundle, worker) == []


def test_bundle_problems_when_no_script_is_found_at_all(tmp_path):
    """#722: a search that finds nothing is a failure, not a pass."""
    assert len(scripts.bundle_problems(tmp_path, tmp_path)) == 1
