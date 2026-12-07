# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Pre-flight rules: SceneFacts + SendPlan -> findings (BA-PF-1, BA-PF-2, BA-PF-3).

Each case changes one fact or choice of a clean send and expects exactly
one finding. PF-E11 and PF-E12 come from the child report and are in
``test_pack_child.py``.
"""
import os

import pytest

from blender_addon.sethlans.core import preflight, zip_package
from blender_addon.sethlans.core.facts import PROJECT_NEW, RENDER_ANIMATION, FileItem, finding
from blender_addon.sethlans.core.paths import path_key

from ._fakes import PROJECT_DIR, leftover, scene_facts, send_plan, stored_connection

GIB = 1024 ** 3
ANIM = dict(render_mode=RENDER_ANIMATION, frame_start=1, frame_end=10, frame_step=1)
NEW = dict(project_mode=PROJECT_NEW, project_id=None, project_series=None)
INSIDE = FileItem(os.path.join(PROJECT_DIR, "tex", "red.png"), "image")
SIBLING = FileItem(os.path.join(PROJECT_DIR + "2", "key.txt"), "image")
MISSING = FileItem(os.path.join(PROJECT_DIR, "gone.png"), "image", "missing")
SEQUENCE = FileItem(os.path.join(PROJECT_DIR, "seq", "f_####.png"), "image", "image sequence")
OUTSIDE_SEQ = FileItem(os.path.join(PROJECT_DIR + "2", "f_0001.png"), "image", "image sequence")
ABSOLUTE_MOVIE = FileItem(os.path.join(PROJECT_DIR, "take.mp4"), "image", "movie; absolute path")
LEAVING_SEQ = FileItem(os.path.join(PROJECT_DIR, "up", "u_0001.png"), "image",
                       "image sequence; leaves the project folder")
ONLINE_TEXT = ("Blender's online access is off (Edit > Preferences > System > Network > Allow Online Access). "
               "Sethlans needs it to reach your farm's manager, even on your local network.")
OSL_TEXT = ("This scene uses Open Shading Language. OSL runs only on the CPU or on OptiX; other cards, "
            "and an NVIDIA card using CUDA, render without it. Choose CPU.")
DENOISER_TEXT = ("This scene uses the OptiX denoiser. It is used only when the worker's Blender uses OptiX; "
                 "otherwise Blender denoises with OpenImageDenoise on the CPU. Choose OpenImageDenoise.")
OPTIX = dict(use_denoising=True, denoiser='OPTIX')


def _evaluate(fact_changes=None, plan_changes=None, connection='stored', task_running=False):
    connection = stored_connection() if connection == 'stored' else connection
    return preflight.evaluate(scene_facts(**(fact_changes or {})), send_plan(**(plan_changes or {})),
                              connection, task_running)


def _case(code, facts=None, plan=None, text=None, connection='stored', running=False, case_id=None):
    return pytest.param(facts, plan, connection, running, code, text, id=case_id or code)


ERROR_CASES = [
    _case('PF-E1', facts=dict(online_access=False), text=ONLINE_TEXT),
    _case('PF-E2', connection=None, text="Connect to a manager first.", case_id='PF-E2-no-store'),
    _case('PF-E2', connection=stored_connection(token=None), case_id='PF-E2-no-token'),
    _case('PF-E3', facts=dict(is_saved=False), text="Save the file first; the farm gets the saved file."),
    _case('PF-E4', facts=dict(is_dirty=True),
          text="The file has unsaved changes. Save it; the farm gets the saved file."),
    _case('PF-E5', facts=dict(engine='LUXCORE'), text="The farm does not render with 'LUXCORE'."),
    _case('PF-E6', plan=dict(frame_start=-1, frame_end=-1), case_id='PF-E6-below-0',
          text="Frames must be 0 to 1048574, start not after end, step 1 or more."),
    _case('PF-E6', plan=dict(frame_start=1048575, frame_end=1048575), case_id='PF-E6-above-max'),
    _case('PF-E6', plan=dict(ANIM, frame_start=10, frame_end=9), case_id='PF-E6-start-after-end'),
    _case('PF-E6', plan=dict(ANIM, frame_step=0), case_id='PF-E6-step-0'),
    _case('PF-E7', plan=dict(job_name=" abc "), case_id='PF-E7-job-3-after-trim',
          text="Names need 4 to 40 characters, with at least one letter or digit."),
    _case('PF-E7', plan=dict(job_name="x" * 41), case_id='PF-E7-job-41'),
    _case('PF-E7', plan=dict(job_name="____"), case_id='PF-E7-empty-slug'),
    _case('PF-E7', plan=dict(NEW, project_name="abc"), case_id='PF-E7-new-project-3'),
    _case('PF-E7', plan=dict(job_name="Кадр один"), case_id='PF-E7-job-without-ascii-slug'),
    _case('PF-E8', plan=dict(project_id=None), text="Pick a project, or choose New."),
    _case('PF-E9', running=True, text="A send is already running."),
]

WARNING_CASES = [
    _case('PF-W1', facts=dict(missing_files=(MISSING,)),
          text="1 files are missing on this computer; they render as missing."),
    _case('PF-W2', facts=dict(unpackable=(SEQUENCE, OUTSIDE_SEQ, ABSOLUTE_MOVIE)),
          text="2 files cannot be packed or zipped; they will be missing on the farm."),
    _case('PF-W3', facts=dict(has_camera=False), text="The scene has no camera; Blender will not render it."),
    _case('PF-W4', facts=dict(file_format='FFMPEG'), text="The scene writes FFMPEG; the farm renders frames as PNG."),
    _case('PF-W5', facts=dict(has_file_output_node=True),
          text="File Output nodes write files the farm does not collect."),
    _case('PF-W7', plan=dict(manager_addon_version="1.1.0"),
          text="This add-on is 1.0.0; the manager offers 1.1.0. Download it from the manager's Plugins page."),
    _case('PF-W10', facts=dict(uses_osl=True), text=OSL_TEXT, case_id='PF-W10-osl-gpu'),
    _case('PF-W10', facts=dict(uses_osl=True), plan=dict(render_device='ANY'), case_id='PF-W10-osl-any'),
    _case('PF-W10', facts=OPTIX, plan=dict(render_device='CPU'), text=DENOISER_TEXT, case_id='PF-W10-optix-cpu'),
]


class TestEvaluate:
    @pytest.mark.parametrize('fact_changes, plan_changes, connection, running, code, text', ERROR_CASES + WARNING_CASES)
    def test_one_rule_broken_gives_its_one_finding(self, fact_changes, plan_changes, connection, running, code, text):
        """BA-PF-2, BA-PF-3: each PF-E and PF-W condition gives its code, level and text, and nothing else."""
        found = _evaluate(fact_changes, plan_changes, connection, running)
        assert [f.code for f in found] == [code]
        assert found[0].level == ('error' if code.startswith('PF-E') else 'warning')
        if text is not None:
            assert found[0].text == text

    @pytest.mark.parametrize('fact_changes, plan_changes', [
        (None, None),
        (None, dict(frame_start=0, frame_end=0)),
        (None, dict(ANIM, frame_start=0, frame_end=1048574, frame_step=1)),
        (None, dict(NEW, job_name="  abcd  ", project_name="x" * 40)),
        (dict(uses_osl=True), dict(render_device='CPU')),
        (dict(use_denoising=False, denoiser='OPTIX'), None),
        (dict(engine='BLENDER_EEVEE_NEXT', uses_osl=True, **OPTIX), None),
        (None, dict(NEW, project_name="Проект")),
        (dict(unpackable=(SEQUENCE,)), None),
    ], ids=['clean', 'frame-0', 'frame-max', 'names-4-and-40', 'osl-cpu', 'optix-denoising-off', 'osl-optix-eevee',
            'project-name-without-ascii-slug', 'sequence-in-the-project-folder-is-zipped'])
    def test_clean_send_has_no_findings(self, fact_changes, plan_changes):
        """BA-PF-2, BA-PF-3 boundaries: frames 0 and 1048574, names of 4 and 40, OSL on CPU, OptiX unused;
        PF-E7's slug rule is for the job name only (the output pattern), so a Cyrillic project name passes."""
        assert _evaluate(fact_changes, plan_changes) == []

    def test_finding_lists_200_items_and_counts_the_rest(self):
        """BA-PF-1: a finding holds up to 200 items, with the count beyond 200."""
        missing = tuple(FileItem(os.path.join(PROJECT_DIR, f"m{i}.png"), "image") for i in range(201))
        [found] = _evaluate(dict(missing_files=missing))
        assert (len(found.items), found.more, found.items[0]) == (200, 1, missing[0])
        assert found.text.startswith("201 files")

    def test_finding_text_and_items_are_cleaned(self):
        """BA-PF-1 with the BA-NET-8 text rule: control and bidi characters leave a finding's text and items."""
        item = FileItem("/p/\u202ex.png\x00", "image\x01", "missing\u200f")
        found = finding('warning', 'PF-W1', "a\u202eb\x07c", [item])
        assert (found.text, found.items) == ("abc", (FileItem("/p/x.png", "image", "missing"),))

    def test_pf_w2_lists_only_what_the_zip_leaves_out(self):
        """PF-W2 / BA-ZIP-2: a file outside the project folder is listed with 'outside the project folder' added to
        its reason; one stored by an absolute path, or by a // path leaving the folder, keeps its reason (the farm
        could not find it in the zip); one inside, stored relative, is zipped and not listed."""
        [found] = _evaluate(dict(unpackable=(SEQUENCE, OUTSIDE_SEQ, ABSOLUTE_MOVIE, LEAVING_SEQ)))
        assert found.items == (FileItem(OUTSIDE_SEQ.path, "image", "image sequence; outside the project folder"),
                               ABSOLUTE_MOVIE, LEAVING_SEQ)

    def test_outside_files_listed_by_folder_parts(self):
        """PF-W8: a sibling folder named like the .blend's folder plus '2' is outside it; the inside file is not listed."""
        [found] = _evaluate(dict(packable_files=(INSIDE, SIBLING)))
        assert (found.code, found.level, found.items) == ('PF-W8', 'warning', (SIBLING,))
        assert found.text == "1 files from outside the .blend's folder will be packed and sent."


E13_42 = ("The farm's Blender 4.2 cannot open files saved with Blender 5.3.0. Choose a project with Blender 4.5 "
          "or newer, or change this project's Blender version on the manager's project page.")
W9_45 = ("The farm renders this project with Blender 4.5; this file was saved with 5.3.0. "
         "Blender reports possible data loss when it opens a newer file.")
EEVEE_LINE = " Its Eevee scene renders with Eevee Next."


class TestFarmVersion:
    @pytest.mark.parametrize('version, engine, series, code, text', [
        ((5, 3, 0), 'CYCLES', (4, 2), 'PF-E13', E13_42),
        ((5, 0, 0), 'CYCLES', (4, 4), 'PF-E13', None),
        ((5, 3, 0), 'BLENDER_EEVEE', (4, 5), 'PF-W9', W9_45 + EEVEE_LINE),
        ((5, 3, 0), 'CYCLES', (4, 5), 'PF-W9', W9_45),
        ((5, 3, 0), 'BLENDER_EEVEE', (5, 0), 'PF-W9',
         "The farm renders this project with Blender 5.0; this file was saved with 5.3.0. "
         "Blender reports possible data loss when it opens a newer file."),
        ((4, 5, 17), 'BLENDER_EEVEE_NEXT', (4, 2), 'PF-W9',
         "The farm renders this project with Blender 4.2; this file was saved with 4.5.17. "
         "Blender reports possible data loss when it opens a newer file."),
        ((4, 5, 17), 'CYCLES', (4, 5), None, None),
        ((5, 3, 0), 'CYCLES', None, None, None),
    ], ids=['5x-on-4.2', '5x-on-4.4', '5x-on-4.5-eevee', '5x-on-4.5-cycles', '5.3-on-5.0-eevee', '4.5-on-4.2-eevee',
            'newer-patch-same-series', 'series-unknown'])
    def test_existing_project_series_against_the_file(self, version, engine, series, code, text):
        """PF-E13 (file minimum newer than the series) and PF-W9 (newer series), compared as (major, minor);
        the Eevee Next line only for a 5.x file on a 4.x series."""
        found = _evaluate(dict(blender_version=version, engine=engine), dict(project_series=series))
        assert [f.code for f in found] == ([code] if code else [])
        if text is not None:
            assert found[0].text == text


class TestAfterPacking:
    @pytest.mark.parametrize('size, zipped, text', [
        (10 * GIB, False, None),
        (11 * GIB, False, "The packed file is 11.0 GiB; the manager takes up to 10 GiB."),
        (11 * GIB, True, "The zip of the project folder is 11.0 GiB; the manager takes up to 10 GiB."),
    ], ids=['10-GiB', 'over-10-GiB', 'zip-over-10-GiB'])
    def test_upload_size_limit(self, size, zipped, text):
        """PF-E10 / BA-ZIP-4: a packed copy, or the zip sent in its place, over 10 GiB blocks the send."""
        found = preflight.pack_findings({'refused': [], 'scene': "Scene", 'leftover': []}, size,
                                        scene_facts(), send_plan(), zipped=zipped)
        assert [f.text for f in found] == ([text] if text else [])

    def test_new_leftovers_warn_once_without_repeating_pf_w2(self):
        """PF-W6 / BA-PF-4: leftovers the first check listed (same path after normpath) are not repeated."""
        known = os.path.join(PROJECT_DIR, "seq", ".", "f_####.png")
        volume = os.path.join(PROJECT_DIR, "smoke", "s_0001.vdb")
        report = {'refused': [], 'scene': "Scene",
                  'leftover': [{'path': known, 'kind': 'image'}, {'path': volume, 'kind': 'volume'}]}
        found = preflight.pack_findings(report, 1024, scene_facts(unpackable=(SEQUENCE,)), send_plan())
        assert [(f.code, f.level, f.text) for f in found] == [('PF-W6', 'warning', "1 more files could not be packed.")]
        assert found[0].items == (FileItem(volume, 'volume', "only the first frame would be packed"),)

    def test_pf_w6_skips_what_the_zip_handled_and_marks_outside_files(self):
        """PF-W6 / BA-ZIP-2: a new leftover the zip step zipped or listed is not repeated; one outside the project
        folder gets 'outside the project folder' added to its reason, one stored by an absolute path says so."""
        zipped = os.path.join(PROJECT_DIR, "smoke", "s_0001.vdb")
        outside = os.path.join(os.path.dirname(PROJECT_DIR), "other", "s_0001.vdb")
        absolute = os.path.join(PROJECT_DIR, "strips", "a.png")
        report = {'refused': [], 'scene': "Scene",
                  'leftover': [leftover(zipped, 'volume'), leftover(outside, 'volume'),
                               leftover(absolute, 'strip', absolute)]}
        found = preflight.pack_findings(report, 1024, scene_facts(), send_plan(), handled={path_key(zipped)})
        assert [f.code for f in found] == ['PF-W6']
        assert found[0].items == (
            FileItem(outside, 'volume', "only the first frame would be packed; outside the project folder"),
            FileItem(absolute, 'strip', "could not be packed; absolute path"))

    def test_zip_findings_list_left_out_files_not_already_missing(self):
        """BA-ZIP-3 / BA-PK-1: files the zip left out are listed under PF-W2 with their reason (not a file PF-W1
        already listed as missing), then the first check's in-folder files the zip does not carry as "not zipped";
        a cut child list adds its own PF-W2, so the send pauses for Send anyway."""
        link = FileItem(os.path.join(PROJECT_DIR, "cache", "jump"), 'cache', "link")
        gone = FileItem(MISSING.path, 'image', "missing")
        selection = zip_package.Selection("shot.blend", skipped=[link, gone])
        facts = scene_facts(missing_files=(MISSING,), unpackable=(SEQUENCE,))
        found = preflight.zip_findings(selection, facts, truncated=True)
        assert [(f.code, f.level) for f in found] == [('PF-W2', 'warning')] * 2
        assert found[0].items == (link, FileItem(SEQUENCE.path, 'image', "not zipped"))
        assert found[0].text == "2 files cannot be packed or zipped; they will be missing on the farm."
        assert found[1].text == ("The packed copy's list of files that stay outside it was cut at 500; more files "
                                 "may be missing on the farm.")
        clean = zip_package.Selection("shot.blend", skipped=[gone], handled={path_key(SEQUENCE.path)})
        assert preflight.zip_findings(clean, facts) == []
