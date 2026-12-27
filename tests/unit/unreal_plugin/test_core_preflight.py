# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The pre-flight rules: one case per code, built from one clean farm with one field changed (UP-PF-2..4, test 14)."""
import dataclasses
import os

import pytest

from tests.unit.unreal_plugin._preflight_world import PRESET_TEXT, PROJECT_DIR


def _graph(w, **changes):
    return {"jobs": (w.job(0, config_mode="graph", **changes), w.job(1))}


def _zip_plan(w, zip_path):
    return {"plan": {"archive_mode": "existing", "existing_zip": zip_path}}


# (code, text, changes as a function of the farm); changes: facts / plan / settings / connection / kwargs / system
CASES = {
    "UP-PF-E1": ("Connect to a manager first (Tools > Sethlans > Connection…).", lambda w: {"connection": None}),
    "UP-PF-E2": ("The farm renders Unreal 5.8 only; this editor is 5.7.1-1234.",
                 lambda w: {"facts": {"engine_version": "5.7.1-1234+++UE5+Release-5.7"}}),
    "UP-PF-E3": ("Tick at least one job.", lambda w: {"plan": {"ticked": ()}}),
    "UP-PF-E4": (PRESET_TEXT.format(job="Cine0"), lambda w: {"facts": {"jobs": (w.job(0, preset_path=None), w.job(1))}}),
    "UP-PF-E5": ("Cine1: '/Game/Seq/Bad Name.X' has characters the farm does not accept (letters, digits, '_' and '-' only).",
                 lambda w: {"facts": {"jobs": (w.job(0), w.job(1, sequence_path="/Game/Seq/Bad Name.X"))}}),
    "UP-PF-E6": ("Save these first; the farm gets the saved files:",
                 lambda w: {"facts": {"dirty_packages": ("/Game/Maps/Main",)}}),
    "UP-PF-E7": ("The project folder or file name cannot be used by the farm: "
                 "uproject_path must end with <Name>.uproject (letters, digits, '_').",
                 lambda w: {"facts": {"project_file": os.path.join(PROJECT_DIR, "1Shot.uproject")}}),
    "UP-PF-E8": ("The project lists the Sethlans plugin. Remove it from the project's plugin list: the plugin is on "
                 "for every project by default, and the project should not depend on it.",
                 lambda w: {"facts": {"uproject": w.uproject(enabled_plugins=("SethlansUnreal",), lists_sethlans=True)}}),
    "UP-PF-E9": ("The manager has no usable Sethlans share set. An admin sets it on the manager.",
                 lambda w: {"plan": {"manager_share_root": ""}}),
    "UP-PF-E10": ("Set and confirm the share folder in Tools > Sethlans > Settings…",
                  lambda w: {"settings": {"share_folder": ""}}),
    "UP-PF-E11": (None, lambda w: _zip_plan(w, os.path.join(os.sep, "elsewhere", "a.zip"))),
    "UP-PF-E12": ("Pick one project; a new name needs 4 to 40 characters.", lambda w: {"plan": {"project_name": "ab"}}),
    "UP-PF-E13": ("A send is already running.", lambda w: {"kwargs": {"task_running": True}}),
    "UP-PF-E14": ("The Sethlans folder is inside this project; the token would travel with the project.",
                  lambda w: {"kwargs": {"store_refusal": "The Sethlans folder is inside this project; "
                                                         "the token would travel with the project."}}),
    "UP-PF-E15": ("Cine0 uses Basic settings, which the farm cannot render. Switch the job to a Graph or a saved Preset.",
                  lambda w: {"facts": {"jobs": (w.job(0, config_mode="basic"), w.job(1))}}),
    "UP-PF-E16": ("This project loads plugins from folders outside it, which the farm does not get: ../Shared. "
                  "Move those plugins into the project's Plugins folder.",
                  lambda w: {"facts": {"uproject": w.uproject(additional_plugin_dirs=("Extra/Plugs", "../Shared"))}}),
    "UP-PF-E17": ("The farm turns the Sethlans plugin off, so the project itself must turn on Movie Render Queue "
                  "(MovieRenderPipeline). Enable it in Edit > Plugins (that writes it into the project file) and save.",
                  lambda w: {"facts": {"uproject": w.uproject(farm_plugins=False)}}),
    "UP-PF-E18": ("Cine0: the preset has a Branch or Select node (Branch, Select), which the farm cannot use yet. Save a "
                  "copy of the preset without any such node and use that copy in the job. A disabled one counts too. "
                  "Give the copy one render layer with one renderer and only the settings this render needs.",
                  lambda w: {"facts": _graph(w, graph_problem="Branch, Select")}, ("UP-PF-E18", "UP-PF-N4")),
    "UP-PF-W1": ("The farm renders Old with 5.8.3-111; this editor is 5.8.4-58902052.",
                 lambda w: {"plan": {"project_mode": "existing", "project_id": "p1", "project_name": "Old",
                                     "project_engine_build": "5.8.3-111"}}),
    "UP-PF-W2": ("This project has C++ code. The zip carries this computer's compiled files; "
                 "workers on another OS cannot load them.", lambda w: {"facts": {"uproject": w.uproject(has_modules=True)}}),
    "UP-PF-W3": ("Your share folder \\\\nas\\other differs from the manager's \\\\nas\\sethlans; "
                 "make sure it is the same folder.",
                 lambda w: {"settings": {"share_folder": r"\\nas\other"}, "system": "win32"}),
    "UP-PF-W5": ("This plugin is 0.0.0; the manager offers 1.2.3. Download it from the manager's Plugins page.",
                 lambda w: {"plan": {"manager_addon_version": "1.2.3"}}),
    "UP-PF-W6": ("The plugin's editor module did not load or is from another build. "
                 "Reinstall the plugin from the manager's Plugins page.", lambda w: {"facts": {"build_stamp": None}}),
    "UP-PF-N1": ("This project uses these plugins; every worker needs them: Alpha, Zed. Plugins installed in the engine "
                 "and on by default (for example from Fab) are not listed; workers need those too.",
                 lambda w: {"facts": {"uproject": w.uproject(enabled_plugins=("Zed",)),
                                      "project_plugins": (("Alpha", False),)}}),
    "UP-PF-N4": ("Job-level graph variable overrides are not sent.", lambda w: {"facts": _graph(w)}),
    "UP-PF-N5": ("Cine0: sent without sound (the preset has no audio output).",
                 lambda w: {"facts": _graph(w, has_audio_output=False)}, ("UP-PF-N4", "UP-PF-N5")),
}


def _apply(w, changes):
    changes = dict(changes)
    system = changes.pop("system", "linux")
    kwargs = changes.pop("kwargs", {})
    return w.run(**changes, system=system, **kwargs)


def test_e16_lists_only_the_entries_outside_the_project_lexically(farm):
    """UP-PF-E16: relative entries resolve against the project folder, absolute ones as they are; inside entries
    (also ``Plugins/../Extra`` and the project folder itself) are fine; the items are the entries as written."""
    outside_abs = os.path.join(os.sep, "elsewhere", "Plugs")
    entries = ("Extra", "Plugins/../Extra2", ".", "../Shot2/Plugs", outside_abs, os.path.join(PROJECT_DIR, "Abs"))
    found = farm.run(facts={"uproject": farm.uproject(additional_plugin_dirs=entries)})
    assert [(f.code, f.items) for f in found] == [("UP-PF-E16", ("../Shot2/Plugs", outside_abs))]


@pytest.mark.parametrize("listed", [(), ("Zed", "PythonScriptPlugin")])
def test_e17_items_are_the_missing_names_and_other_plugins_do_not_count(farm, listed):
    """UP-PF-E17: the items are the missing farm plugin names; listing other plugins (even Python) does not clear it."""
    found = farm.run(facts={"uproject": farm.uproject(farm_plugins=False, enabled_plugins=listed)})
    assert [(f.code, f.items) for f in found if f.level == "error"] == [("UP-PF-E17", ("MovieRenderPipeline",))]


def test_e17_matches_the_name_without_case(farm):
    """UP-PF-E17: a listed name is compared case-insensitively."""
    found = farm.run(facts={"uproject": farm.uproject(farm_plugins=False, enabled_plugins=("MOVIERENDERPIPELINE",))})
    assert [f.code for f in found] == []


def test_a_uproject_that_turns_on_movie_render_queue_has_no_e17(farm):
    """UP-PF-E17: the clean case; no finding at all."""
    assert farm.run(facts={"uproject": farm.uproject()}) == []


def test_the_clean_world_has_no_finding(farm):
    """UP-PF-2..4: nothing to say about a good send."""
    assert farm.run() == []


@pytest.mark.parametrize("code", sorted(CASES))
def test_one_field_changed_gives_exactly_that_code(farm, code):
    """UP-PF-2..4: each code, its level, its words, and no other code (code W4 is not used)."""
    text, make = CASES[code][:2]
    expected = CASES[code][2] if len(CASES[code]) > 2 else (code,)
    found = _apply(farm, make(farm))
    assert tuple(f.code for f in found) == expected
    wanted = next(f for f in found if f.code == code)
    assert wanted.level == {"E": "error", "W": "warning", "N": "note"}[code[6]]
    if text is not None:
        assert wanted.text == text


def test_e6_items_and_zip_mode_only(farm):
    """UP-PF-E6: with a zip the artist made, unsaved packages do not matter."""
    assert _apply(farm, CASES["UP-PF-E6"][1](farm))[0].items == ("/Game/Maps/Main",)
    zip_path = os.path.join(farm.share, "a.zip")
    assert farm.run(facts={"dirty_packages": ("/Game/X",)}, plan={"archive_mode": "existing", "existing_zip": zip_path}) == []


@pytest.mark.parametrize("version", ["5.8.4-0+++x", "garbage"])
def test_e2_covers_a_bad_build_changelist_zero_and_another_series(farm, version):
    """UP-PF-E2: unparsable, changelist 0 and a series the plugin does not list."""
    found = farm.run(facts={"engine_version": version})
    assert [f.code for f in found] == ["UP-PF-E2"]
    assert found[0].text.startswith("The farm renders Unreal 5.8 only; this editor is ")


@pytest.mark.parametrize(("changes", "codes"), [
    ({"map_path": ""}, ["UP-PF-E4"]),
    ({"sequence_path": ""}, ["UP-PF-E4"]),
    ({"config_mode": "graph", "preset_path": None}, ["UP-PF-E4", "UP-PF-N4"]),
    ({"config_mode": "basic", "map_path": "", "preset_path": None}, ["UP-PF-E15"]),
    ({"config_mode": "basic", "map_path": "bad path"}, ["UP-PF-E15"]),
    ({"map_path": "bad path"}, ["UP-PF-E5"]),
    ({"preset_path": "/Game/P/ü.ü"}, ["UP-PF-E5"]),
])
def test_job_rules_e4_e5_e15(farm, changes, codes):
    """UP-PF-2: a Basic job gives E15 only; a missing path gives E4 (E5 checks the paths that are there)."""
    found = farm.run(facts={"jobs": (farm.job(0, **changes), farm.job(1))})
    assert [f.code for f in found] == codes


def test_e4_and_e5_come_once_per_job_and_path_in_code_order(farm):
    """UP-PF-2: one finding per bad job (E4) and per bad path (E5); E4 before E5 before E15."""
    jobs = (farm.job(0, map_path="bad", sequence_path="/Game/S.S", preset_path="also bad"),
            farm.job(1, map_path=""), farm.job(2, config_mode="basic"))
    found = farm.run(facts={"jobs": jobs}, plan={"ticked": (0, 1, 2)})
    assert [f.code for f in found] == ["UP-PF-E4", "UP-PF-E5", "UP-PF-E5", "UP-PF-E15"]


def test_an_unticked_job_is_ignored(farm):
    """UP-PF-2: only ticked jobs are judged (a Basic job with no map, unticked, gives nothing)."""
    jobs = (farm.job(0, config_mode="basic", map_path=""), farm.job(1))
    assert farm.run(facts={"jobs": jobs}, plan={"ticked": (1,)}) == []


def test_e7_with_a_bad_folder_name_and_a_trailing_separator(farm):
    """UP-PF-E7: the project folder ends in a separator; its last name is still checked."""
    folder = os.path.join(os.sep, "p", "bad:name") + os.sep
    found = farm.run(facts={"project_dir": folder, "project_file": os.path.join(folder, "Shot.uproject")})
    assert [f.code for f in found] == ["UP-PF-E7"]


def test_a_ticked_index_the_queue_does_not_have_is_a_loud_error(farm):
    """UP-PF-1: a plan naming a job not in the facts is a fault of the caller."""
    with pytest.raises(ValueError, match="index 9"):
        farm.run(plan={"ticked": (0, 9)})


def test_e7_shows_the_uproject_error(farm):
    """UP-PF-E7: a ``.uproject`` that could not be read; the glue passes its reason (no E17)."""
    found = farm.run(facts={"uproject_error": "the .uproject cannot be read"})
    assert [f.text for f in found] == ["The project folder or file name cannot be used by the farm: "
                                       "the .uproject cannot be read."]


def test_e9_for_a_share_root_that_fails_the_unc_rules(farm):
    """UP-PF-E9: failing the UNC rules (the empty root is the case above)."""
    root = r"\\nas\ipc$"
    assert [f.code for f in farm.run(plan={"manager_share_root": root})] == ["UP-PF-E9"]


@pytest.mark.parametrize("project", [{"project_ticks": 0}, {"project_ticks": 2}, {"project_name": "   a   "},
                                     {"project_name": "x" * 41},
                                     {"project_mode": "existing", "project_id": ""}])
def test_e12_variants(farm, project):
    """UP-PF-E12: no tick, two ticks, a name outside 4-40 after trimming, an existing project not chosen."""
    assert [f.code for f in farm.run(plan=project)] == ["UP-PF-E12"]


@pytest.mark.parametrize("project", [{"project_name": "  abcd  "}, {"project_name": "x" * 40},
                                     {"project_mode": "existing", "project_id": "p", "project_name": "ab"}])
def test_e12_accepts(farm, project):
    """UP-PF-E12: 4 and 40 characters pass; an existing project is judged by its id, not the new name."""
    assert farm.run(plan=project) == []


def test_e1_for_a_store_without_a_token(farm):
    """UP-PF-E1: a store with the token removed (the manager revoked it) is not connected."""
    stored = dataclasses.replace(farm.connection, token=None)
    assert [f.code for f in farm.run(connection=stored)] == ["UP-PF-E1"]


def test_e11_accepts_a_zip_inside_the_share(farm):
    """UP-PF-E11: a ``.zip`` inside the saved share folder."""
    assert farm.run(plan={"archive_mode": "existing", "existing_zip": os.path.join(farm.share, "up", "a.zip")}) == []


@pytest.mark.parametrize("name", ["a.txt", "COM1.zip"])
def test_e11_refuses_a_file_that_is_not_a_good_zip_name(farm, name):
    """UP-PF-E11: not a ``.zip``, or a share-relative path the farm refuses."""
    found = farm.run(plan={"archive_mode": "existing", "existing_zip": os.path.join(farm.share, name)})
    assert [f.code for f in found] == ["UP-PF-E11"]
    assert found[0].text == f"Pick a zip inside the share folder {farm.share}."


def test_e11_is_lexical_nothing_picked_a_sibling_folder_or_the_share_itself_is_refused(farm):
    """UP-PF-E11: no file access; nothing picked, a same-prefix sibling and the share itself are not inside."""
    for zip_path in ("", farm.share + "-other" + os.sep + "a.zip", farm.share):
        found = farm.run(plan={"archive_mode": "existing", "existing_zip": zip_path})
        assert [f.code for f in found] == ["UP-PF-E11"], zip_path


def test_with_no_share_folder_e10_is_the_only_share_error(farm):
    """UP-PF-E10, E11: an empty share folder is E10; E11 would name no folder."""
    found = farm.run(settings={"share_folder": ""}, plan={"archive_mode": "existing", "existing_zip": ""})
    assert [f.code for f in found] == ["UP-PF-E10"]
