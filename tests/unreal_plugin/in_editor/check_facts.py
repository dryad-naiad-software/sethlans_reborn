# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test 21 (UP-PF-1, UP-CPP-3, UP-SND-5): the glue's readers on the fixture project, in a ``-run=pythonscript``
commandlet.

The fixture's saved queue is copied into the editor's own queue (``MoviePipelineQueueSubsystem.get_queue()``, which
is what the glue reads) and ``queue_facts.read()`` and ``editor_facts.read()`` are run. Checked: the seven jobs by
name in queue order with mode, map, sequence and preset path (the worker's rule for the audio output on the two
graphs), none of them a graph the farm refuses (#745); the engine build; the stamp; the project file as a full path;
a package the script dirties is found.
Recorded for the spec: the raw project file text, the raw dirty map names, and ``unreal.is_editor``.
"""
import importlib.util
import json
import os
import sys

import unreal

sys.path.insert(0, os.environ["SETHLANS_EDITOR_TEST_SCRIPTS"])
from _report import finish, load_params, new_report, record, run  # noqa: E402
from sethlans_unreal._build import SOURCE_DIGEST  # noqa: E402
from sethlans_unreal.core.rules import editor_build  # noqa: E402
from sethlans_unreal.glue.editor_facts import dirty_packages, engine_version, project_dir, project_file  # noqa: E402
from sethlans_unreal.glue.editor_facts import read as read_editor  # noqa: E402
from sethlans_unreal.glue.queue_facts import read as read_queue  # noqa: E402

# (job name, config mode, which asset the preset path is, has_audio_output), in the fixture's queue order
EXPECTED = (("Graph", "graph", "audio", True), ("GraphNoAudio", "graph", "silent", False),
            ("Preset", "preset", "preset", True), ("Basic", "basic", None, False),
            ("GraphThenPreset", "preset", "preset", True), ("GraphThenPresetMode", "preset", None, True),
            ("PresetChanged", "preset", None, True))
PACKAGE = "/Game/SethlansFixture/Fixture_Seq"  # the sequence's package; it is dirtied through a listed name


def load_queue(fixture):
    saved = unreal.load_asset(fixture["assets"]["queue"])
    live = unreal.get_editor_subsystem(unreal.MoviePipelineQueueSubsystem).get_queue()
    if saved is None or live.copy_from(saved) is None:
        raise RuntimeError("the fixture queue could not be copied into the editor's queue")
    return True, ""


def job_rows(fixture):
    assets = fixture["assets"]
    paths = {"audio": assets["graphs"][0], "silent": assets["graphs"][1], "preset": assets["preset"], None: None}
    jobs = read_queue()
    rows = [(job, vars(job)) for job in jobs]
    names = [row["name"] for _job, row in rows]
    if names != [name for name, *_rest in EXPECTED]:
        return jobs, [f"job names {names}"]
    wrong = []
    for (name, mode, which, audio), (_job, row) in zip(EXPECTED, rows):
        want = {"config_mode": mode, "preset_path": paths[which], "has_audio_output": audio, "graph_problem": "",
                "map_path": assets["map"], "sequence_path": assets["sequence"]}
        got = {key: row[key] for key in want}
        if got != want:
            wrong.append(f"{name}: got {got}, want {want}")
    return jobs, wrong


def check_jobs(fixture):
    jobs, wrong = job_rows(fixture)
    return not wrong, "; ".join(wrong) or f"{len(jobs)} jobs"


def worker_audio_rule(params, fixture):
    """The worker's ``output_facts(...)["can_sound"]`` on the two fixture graphs, equal to the glue's reading."""
    spec = importlib.util.spec_from_file_location("sethlans_preset_facts_under_test", params["facts_script"])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    outputs = vars(module)["output_facts"]
    graphs = fixture["assets"]["graphs"]
    worker = [outputs(unreal.load_asset(path), "graph")["can_sound"] for path in graphs]
    glue = {row["name"]: row["has_audio_output"] for row in (vars(job) for job in read_queue())}
    got = [glue["Graph"], glue["GraphNoAudio"]]
    return worker == got == [True, False], f"worker {worker}, glue {got}"


def check_engine(params):
    version = engine_version()
    return editor_build(version) == params["engine_build"], f"{version!r}, the engine's build is {params['engine_build']}"


def check_stamp(params):
    stamp = vars(read_editor(read_queue()))["build_stamp"]
    return stamp == SOURCE_DIGEST == params["digest"], f"module {stamp!r}, _build {SOURCE_DIGEST!r}"


def check_project(params):
    found, want = project_file(), params["project_file"]
    same = found is not None and os.path.isabs(found) and os.path.normcase(found) == os.path.normcase(want)
    folder_ok = project_dir() == os.path.dirname(found or "")
    return same and folder_ok, f"project_file {found!r}, wanted {want!r}"


def check_dirty():
    before = dirty_packages()
    sequence = unreal.load_asset(PACKAGE)
    sequence.set_playback_end(sequence.get_playback_end() + 1)
    after = dirty_packages()
    return PACKAGE not in before and PACKAGE in after, f"before {list(before)}, after {list(after)}"


def record_evidence(report):
    """Evidence only; a failure here is a failed check, and the report is still written."""
    run(report, "evidence recorded", evidence, report)


def evidence(report):
    record(report, "project_file_raw", unreal.Paths.get_project_file_path())
    dirty_maps = unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages()
    record(report, "dirty_map_names_raw", [package.get_name() for package in dirty_maps])
    function = vars(unreal).get("is_editor")  # not on the list yet: only this run can tell
    record(report, "unreal.is_editor", "missing" if function is None else repr(function()))
    record(report, "command_line", unreal.SystemLibrary.get_command_line())
    return True, ""


def main():
    params = load_params()
    with open(params["fixture_report"], encoding="utf-8") as handle:
        fixture = json.load(handle)
    report = new_report(21)
    run(report, "fixture queue copied into the editor", load_queue, fixture)
    run(report, "the seven jobs", check_jobs, fixture)
    run(report, "audio output equals the worker's rule", worker_audio_rule, params, fixture)
    run(report, "engine build", check_engine, params)
    run(report, "build stamp", check_stamp, params)
    run(report, "project file", check_project, params)
    run(report, "a dirtied package is found", check_dirty)
    record_evidence(report)
    finish(report)


main()  # the commandlet runs the file; it is never imported
