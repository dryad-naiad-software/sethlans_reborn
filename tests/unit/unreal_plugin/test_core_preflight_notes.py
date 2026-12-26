# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pre-flight warnings and notes: the cases that do not apply, the lists and the order (UP-PF-3, UP-PF-4, test 14).

The one-case-per-code test is in ``test_core_preflight``; ``farm`` (conftest) is the clean world.
"""
import pytest


@pytest.mark.parametrize(("make", "kwargs"), [
    (lambda w: {"settings": {"share_folder": r"\\NAS\Sethlans"}}, {"system": "win32"}),
    (lambda w: {"settings": {"share_folder": r"\\nas\other"}}, {"system": "linux"}),
    (lambda w: {"settings": {"share_folder": "D:\\local"}}, {"system": "win32"}),
    (lambda w: {"plan": {"project_mode": "existing", "project_id": "p", "project_engine_build": "5.8.4-58902052"}}, {}),
    (lambda w: {"plan": {"project_engine_build": "5.1.1-1"}}, {}),
    (lambda w: {"plan": {"manager_addon_version": ""}}, {}),
])
def test_warnings_that_do_not_apply(farm, make, kwargs):
    """UP-PF-3: W3 only on Windows with two different UNC roots (case aside); W1 only for an existing project
    whose build differs; W5 only when the manager's version is known and differs."""
    assert farm.run(**make(farm), **kwargs) == []


def test_n1_lists_both_plugin_lists_merged_sorted_without_sethlans_and_the_engines_farm_plugins(farm):
    """UP-PF-N1: the .uproject's enabled plugins and the project folder's, one sorted list, without Sethlans or the
    farm and Movie Render Queue plugins (any case)."""
    facts = {"uproject": farm.uproject(
        enabled_plugins=("Zed", "Mid", "sethlansunreal", "MOVIERENDERPIPELINE", "pythonscriptplugin", "SequencerScripting")),
             "project_plugins": (("Alpha", False), ("Mid", True))}
    found = farm.run(facts=facts)
    text = next(f.text for f in found if f.code == "UP-PF-N1")
    assert "every worker needs them: Alpha, Mid, Zed." in text


def test_w2_lists_the_project_and_the_plugins_with_cpp_modules_as_items(farm):
    """UP-PF-W2: the .uproject's own Modules and each project plugin's, by name."""
    facts = {"uproject": farm.uproject(has_modules=True), "project_plugins": (("Alpha", False), ("Mid", True))}
    found = farm.run(facts=facts)
    assert [(f.code, f.items) for f in found if f.code == "UP-PF-W2"] == [("UP-PF-W2", ("Shot", "Mid"))]
    only_plugin = farm.run(facts={"project_plugins": (("Mid", True),)})
    assert [(f.code, f.items) for f in only_plugin if f.code == "UP-PF-W2"] == [("UP-PF-W2", ("Mid",))]


def test_n4_once_and_n5_once_per_graph_job_without_sound(farm):
    """UP-PF-N4, N5: one N4 for two graph jobs; N5 only for the one without an audio output; presets never."""
    jobs = (farm.job(0, config_mode="graph", has_audio_output=False), farm.job(1, config_mode="graph"),
            farm.job(2, has_audio_output=False))
    found = farm.run(facts={"jobs": jobs}, plan={"ticked": (0, 1, 2)})
    assert [(f.code, f.text) for f in found] == [
        ("UP-PF-N4", "Job-level graph variable overrides are not sent."),
        ("UP-PF-N5", "Cine0: sent without sound (the preset has no audio output)."),
    ]


def test_findings_come_errors_then_warnings_then_notes(farm):
    """UP-PF-2..4: the order of the list, and ``has_errors``."""
    facts = {"build_stamp": None, "jobs": (farm.job(0, config_mode="graph"), farm.job(1))}
    found = farm.run(facts=facts, connection=None, plan={"manager_share_root": "", "manager_addon_version": "9.9.9"})
    assert [f.code for f in found] == ["UP-PF-E1", "UP-PF-E9", "UP-PF-W5", "UP-PF-W6", "UP-PF-N4"]
    assert farm.pre.has_errors(found) and not farm.pre.has_errors(found[2:])


def test_a_refused_graph_blocks_per_job_and_gets_no_sound_note(farm):
    """#745: one E18 per ticked job whose graph the farm refuses, naming the job and the reason, and no N5 for it (its
    audio output can be one Unreal does not list); the other graph job without sound keeps its N5."""
    jobs = tuple(farm.job(index, config_mode="graph", has_audio_output=False, graph_problem=problem)
                 for index, problem in enumerate(("Branch", "subgraphs", "", "Select")))
    found = farm.run(facts={"jobs": jobs}, plan={"ticked": (0, 1, 2)})
    assert [f.code for f in found] == ["UP-PF-E18", "UP-PF-E18", "UP-PF-N4", "UP-PF-N5"]
    assert found[0].text.startswith("Cine0: the preset has a Branch or Select node (Branch), which the farm cannot use yet. ")
    assert found[1].text == (
        "Cine1: the preset uses subgraphs, which the farm cannot use yet. Save a copy of the preset without any "
        "subgraph node and use that copy in the job. A disabled or unconnected one counts too. Give the copy one render "
        "layer with one renderer and only the settings this render needs.")
    assert found[3].text.startswith("Cine2: ") and farm.pre.has_errors(found)
