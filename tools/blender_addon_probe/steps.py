# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The probe's steps for one Blender build (Blender add-on spec, chunk 0).

Each step starts Blender through ``blender_run`` (scratch user folders,
``--background --factory-startup``) and returns plain data for the report.
Fixtures are copied into the step's work folder first; the committed files
in ``tests/assets/blender_addon/`` are never opened in place.
"""

import shutil
import zipfile
from pathlib import Path

from tools.blender_addon_probe import blender_run as br

HERE = Path(__file__).resolve().parent
IN_BLENDER = HERE / "in_blender"
EXTENSION_SRC = HERE / "probe_extension"
FIXTURES = HERE.parents[1] / "tests" / "assets" / "blender_addon"
CLI_FLAGS = ["--background", "--factory-startup", "--disable-autoexec", "-Y", "--offline-mode", "--online-mode",
             "--python-exit-code", "--command", "--python-expr", "--enable-event-simulate", "BLENDER_USER_RESOURCES"]
# Pixels read from each packed fixture's render: red plane left, linked library's blue prop right.
# The extras file has no camera: it is opened alone for its Geometry Nodes bake only.
PIXELS = {"packable": ["16,16"], "mixed": ["8,16", "24,16"], "extras": []}
ZIP_TIME = (1980, 1, 1, 0, 0, 0)


class Step:
    """One Blender build's work folder and environment."""

    def __init__(self, exe, work):
        self.exe, self.work = Path(exe), Path(work)
        self.work.mkdir(parents=True, exist_ok=True)
        self.env = br.scratch_env(self.work / "scratch")

    def script(self, name, args, **kw):
        return br.run_script(self.exe, str(IN_BLENDER / name), [str(a) for a in args], self.env, **kw)


def cli_flags(step):
    """Which command-line flags ``--help`` lists (the CLI row of the Verified table)."""
    text = br.run(step.exe, ["--help"], step.env)["output"]
    return {flag: flag in text for flag in CLI_FLAGS}


def exit_code_order(step):
    """Exit code of a raising script with ``--python-exit-code 3`` before and after ``--python`` (item 13)."""
    script = step.work / "raise.py"
    script.write_text("raise RuntimeError('probe')\n", encoding="utf-8")
    base = ["--background", "--factory-startup"]
    before = br.run(step.exe, base + ["--python-exit-code", "3", "--python", script], step.env)
    after = br.run(step.exe, base + ["--python", script, "--python-exit-code", "3"], step.env)
    return {"exit_code_before_python": before["exit"], "exit_code_after_python": after["exit"]}


def build_extension_zip(dest):
    """The stand-in add-on as a zip: sorted names, fixed dates, manifest at the root (BA-AD-7 style)."""
    files = sorted(p for p in EXTENSION_SRC.rglob("*")
                   if p.is_file() and "__pycache__" not in p.parts and p.suffix in (".py", ".toml"))
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in files:
            info = zipfile.ZipInfo(file.relative_to(EXTENSION_SRC).as_posix(), ZIP_TIME)
            info.external_attr = 0o644 << 16
            zf.writestr(info, file.read_bytes(), zipfile.ZIP_DEFLATED)
    return dest


def extension(step):
    """``extension validate`` and ``install-file``, then the installed add-on's names (items 8, 14)."""
    zip_path = build_extension_zip(step.work / "sethlans-probe.zip")
    cmd = ["--background", "--factory-startup", "--command", "extension"]
    validate = br.run(step.exe, cmd + ["validate", zip_path], step.env)
    install = br.run(step.exe, cmd + ["install-file", "-r", "user_default", "-e", zip_path], step.env)
    result = {"validate_exit": validate["exit"], "validate_output": br.warnings_in(validate["output"])
              or validate["output"].strip().splitlines()[-3:],
              "install_exit": install["exit"], "install_output": install["output"].strip().splitlines()[-3:]}
    out = step.work / "installed.json"
    run = step.script("probe_installed.py", [out])
    result["installed"] = br.read_json(out, run)
    return result


def api(step, target=None):
    """Names, formats, operator memory, the child start, and the pinned request when ``target`` is given."""
    out = step.work / "api.json"
    args = [out] + ([target.port, target.fingerprint] if target is not None else [])
    hits_before = target.hits() if target is not None else 0
    run = step.script("probe_api.py", args)
    result = br.read_json(out, run)
    if target is not None:
        result["tls_target"] = {"requests_reached": target.hits() - hits_before, "binds": target.binds}
    return result


def copy_fixtures(dest):
    """A scratch copy of the committed fixtures."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(FIXTURES, dest, ignore=shutil.ignore_patterns("*.py", "*.md", "__pycache__"))
    return dest


def extras(step):
    folder = step.work / "extras"
    out = step.work / "extras.json"
    return folder / "extras.blend", br.read_json(out, step.script("probe_extras.py", [folder, out]))


def pack(step, blend, name):
    """The BA-PK-1 child on ``blend``; returns the report and the packed copy's path."""
    out_dir = step.work / "packed"
    out_dir.mkdir(exist_ok=True)
    packed, report = out_dir / (name + ".blend"), out_dir / (name + ".json")
    before = ["--disable-autoexec", "--offline-mode"]
    run = step.script("probe_pack.py", [packed, report, step.work / "addon_user"], before=before, blend=blend)
    result = br.read_json(report, run)
    result["exit"], result["warnings"] = run["exit"], br.warnings_in(run["output"])
    return result, packed


def open_alone(step, packed, name, points, gpu_eevee=False):
    """Open ``packed`` from an empty folder, as a worker would, and render it (items 4, 18).

    ``gpu_eevee`` also renders an Eevee scene, on the GPU; the probe asks for it
    only with ``run_probe.py --allow-gpu``.
    """
    alone = step.work / "alone" / name
    if alone.exists():
        shutil.rmtree(alone)
    alone.mkdir(parents=True)
    copy = alone / packed.name
    shutil.copyfile(packed, copy)
    out = step.work / ("open-%s.json" % name)
    flags = ["--gpu-eevee"] if gpu_eevee else []
    run = step.script("probe_open.py", [out, alone / "render.png", *points, *flags], before=["--disable-autoexec"],
                      blend=copy)
    result = br.read_json(out, run)
    result["exit"], result["warnings"] = run["exit"], br.warnings_in(run["output"])
    return result


def ui(step):
    """The windowed run of ``probe_ui.py`` on a scratch copy of ``mixed.blend`` (items 6, 10, 15).

    Desktop only. ``probe_ui.py`` quits by itself within 25 s; this process
    is killed after 60 s if it has not.
    """
    fixtures = copy_fixtures(step.work / "ui_fixtures")
    out = step.work / "ui.json"
    args = ["--factory-startup", "--enable-event-simulate", fixtures / "mixed.blend",
            "--python", IN_BLENDER / "probe_ui.py", "--", out, step.work / "ui_saved.blend"]
    run = br.run(step.exe, args, step.env, timeout=60)
    result = br.read_json(out, run)
    result["exit"] = run["exit"]
    return result
