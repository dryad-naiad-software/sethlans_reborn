# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test 23, the farm launch with a broken module (UP-MW-1; Windows only: ``command.py`` builds Windows paths).

A copy of the throwaway project lists ``MovieRenderPipeline`` enabled (the farm turns this plugin off, and its
dependencies go with it; Python comes in through Movie Render Pipeline -> SequencerScripting -> PythonScriptPlugin,
and this run is the proof of that chain) and has the plugin's module file replaced by a few bytes. Two prep
launches are built by the worker's own ``command.build_prep``:

- the **control** run, the worker's argv minus the ``-DisablePlugins=`` token, must exit non-zero with the engine's
  "failed to load because module" line, which proves the broken file is really loaded;
- the **flagged** run, the worker's argv, must not mount the plugin and must pass the worker's own result check
  (``queue_prep.result_ok`` and ``read_result``).
"""
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

from sethlans_worker_agent.unreal_executor import command, farm_defaults, job_dir, queue_prep

import editor_runs as runs
from tools.unreal_plugin_builder import load_test, procs
from tools.unreal_plugin_builder.errors import BuildFailed

PREP_TIMEOUT = 600
LOAD_FAILURE = "Plugin 'SethlansUnreal' failed to load because module"
MOUNT_LINE = "Mounting Project plugin SethlansUnreal"
FARM_PLUGIN_NAMES = ("MovieRenderPipeline",)  # mirrors ``FARM_PLUGINS`` in the plugin's ``core/rules.py``
NOT_COPIED = ("Saved", "Intermediate", "DerivedDataCache")
BROKEN_BYTES = b"not a module"
MODULE_GLOB = "UnrealEditor-SethlansUnreal*.dll"


def farm_uproject(body) -> dict:
    """The copy's ``.uproject``: the plugin the farm needs, enabled (the throwaway project lists none)."""
    return dict(body, Plugins=[{"Name": name, "Enabled": True} for name in FARM_PLUGIN_NAMES])


def break_module(plugin_dir) -> Path:
    """Replace the plugin's Windows module file by a few bytes; it must exist (else the test proves nothing)."""
    found = sorted((Path(plugin_dir) / "Binaries" / "Win64").glob(MODULE_GLOB))
    if len(found) != 1:
        raise BuildFailed(f"expected one {MODULE_GLOB} in {plugin_dir}, found {[p.name for p in found]}")
    found[0].write_bytes(BROKEN_BYTES)
    return found[0]


def make_copy(s: runs.Session) -> Path:
    """``<work>/farm_project``: the fixture project, the plugin broken, the farm plugins listed."""
    source = s.uproject.parent
    folder = s.work / "farm_project"
    shutil.copytree(source, folder, ignore=shutil.ignore_patterns(*NOT_COPIED))
    uproject = folder / s.uproject.name
    uproject.write_text(json.dumps(farm_uproject(json.loads(uproject.read_text(encoding="utf-8"))), indent=1) + "\n",
                        encoding="utf-8")
    break_module(folder / "Plugins" / "SethlansUnreal")
    return uproject


def copy_scripts(s: runs.Session) -> Path:
    """The worker's UE scripts under the cache folder (the prep's ``-script=`` must lie under it)."""
    folder = s.cache_dir / "scripts"
    folder.mkdir()
    for name in job_dir.UE_SCRIPTS:
        shutil.copyfile(job_dir.SCRIPTS_SOURCE / name, folder / name)
    return folder


def job_params(fixture) -> SimpleNamespace:
    """What ``queue_prep`` reads of a ``JobParams`` for one standalone frame of the fixture."""
    assets = fixture["assets"]
    return SimpleNamespace(job_id=1, is_pilot=False, map=assets["map"], sequence=assets["sequence"],
                           preset=assets["preset"], output_format="PNG", frame=0, seq=None,
                           merged=tuple(farm_defaults.FARM_CVARS.items()))


def prep_launch(s: runs.Session, uproject, scripts, fixture, folder, port):
    """``(launch, params, result path)``: the worker's prep command for the copy project."""
    params, result = job_params(fixture), folder / "prep_result.json"
    output, params_path = folder / "output", folder / "params.json"
    output.mkdir(parents=True)
    queue_prep.write_json(params_path, queue_prep.prep_params(params, str(output), str(result), str(scripts)))
    editor = str(Path(s.root) / "Engine" / "Binaries" / load_test.EDITORS[s.platform])
    ctx = command.context_for(editor, s.cache_dir, port)
    launch = command.build_prep(ctx, uproject, scripts / job_dir.PREP_SCRIPT, folder / "editor.log", params_path,
                                params.merged)
    return launch, params, result


def without_disable_plugins(args) -> list:
    return [a for a in args if not a.lower().startswith("-disableplugins=")]


def judge_control(code, text) -> tuple:
    if code in (0, None):
        return False, f"the control run exited {code}; the broken module should end it"
    if LOAD_FAILURE not in text:
        return False, f"the control run's log has no '{LOAD_FAILURE}' line: the broken file was not loaded"
    return True, ""


def judge_flagged(text, result_ok, error) -> tuple:
    if MOUNT_LINE in text:
        return False, f"the flagged run's log has '{MOUNT_LINE}': the plugin was mounted"
    if not result_ok:
        return False, f"the flagged run did not pass the worker's result check: {error or 'no ok result'}"
    return True, ""


def _launch(s, args, env, folder, name):
    runs.before_launch()
    out = folder / f"{name}.stdout.log"
    result = procs.run_logged(list(args), env, s.cache_dir, out, PREP_TIMEOUT, s.work)
    if result.killed:
        print(f"killed leftover processes after {name}: {list(result.killed)}", file=sys.stderr)
    return result, runs.log_text(folder / "editor.log", out)


def read_error(result, params) -> str:
    """The worker's own reading of the result: empty when it is valid, else why not."""
    try:
        queue_prep.read_result(result, params)
    except queue_prep.PrepError as exc:
        return str(exc)
    return ""


def run_farm(s: runs.Session, fixture) -> tuple:
    """``(passed, why)`` of the control and the flagged run."""
    if s.platform != "Win64":
        return True, "skipped: the worker's prep command is Windows only"
    uproject, scripts = make_copy(s), copy_scripts(s)
    control, params, _result = prep_launch(s, uproject, scripts, fixture, s.cache_dir / "farm-control", load_test.free_port())
    done, text = _launch(s, without_disable_plugins(control.args), control.env, s.cache_dir / "farm-control", "control")
    passed, why = judge_control(done.code, text)
    if not passed or done.timed_out:
        return False, why or f"the control run did not end in {PREP_TIMEOUT} s"
    flagged, params, result = prep_launch(s, uproject, scripts, fixture, s.cache_dir / "farm-flagged", load_test.free_port())
    done, text = _launch(s, flagged.args, flagged.env, s.cache_dir / "farm-flagged", "flagged")
    if done.timed_out:
        return False, f"the flagged run did not end in {PREP_TIMEOUT} s"
    error = read_error(result, params)  # always, as the worker does
    return judge_flagged(text, queue_prep.result_ok(result) and not error, error)
