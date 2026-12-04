# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Request bodies of a send (BA-UP-4; the upload's file name, BA-UP-3).
"""
import datetime

import pytest

from blender_addon.sethlans.core import payloads
from blender_addon.sethlans.core.facts import RENDER_ANIMATION

from ._fakes import scene_facts, send_plan

JOB_KEYS = {"name", "asset_id", "start_frame", "end_frame", "render_engine", "render_device",
            "render_settings", "output_file_pattern"}
FORMAT = "render.image_settings.file_format"
QUALITY = "render.image_settings.quality"
DEPTH = "render.image_settings.color_depth"


class TestRenderRequest:
    def test_still_is_a_job_of_one_frame(self):
        """BA-UP-4 Still: POST /api/jobs/ with exactly the table's keys, start == end; no cycles_feature_set."""
        plan = send_plan(frame_start=12, frame_end=40, job_name="  Shot one  ")
        kind, body = payloads.render_request(plan, scene_facts(), "a-1", "p-1")
        assert kind == 'job'
        assert set(body) == JOB_KEYS
        assert (body["name"], body["asset_id"], body["start_frame"], body["end_frame"]) == ("Shot one", "a-1", 12, 12)
        assert body["render_device"] == "GPU"

    def test_animation_adds_project_and_step(self):
        """BA-UP-4 Animation: POST /api/animations/ with the job keys plus project and frame_step."""
        plan = send_plan(render_mode=RENDER_ANIMATION, frame_start=1, frame_end=48, frame_step=2)
        kind, body = payloads.render_request(plan, scene_facts(), "a-1", "p-1")
        assert kind == 'animation'
        assert set(body) == JOB_KEYS | {"project", "frame_step"}
        assert (body["project"], body["start_frame"], body["end_frame"], body["frame_step"]) == ("p-1", 1, 48, 2)

    @pytest.mark.parametrize('engine, farm', [
        ('CYCLES', 'CYCLES'),
        ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'),
        ('BLENDER_EEVEE_NEXT', 'BLENDER_EEVEE_NEXT'),
        ('BLENDER_WORKBENCH', 'WORKBENCH'),
    ])
    def test_engine_mapping(self, engine, farm):
        """BA-UP-4 render_engine: Cycles as is, both Eevee names to BLENDER_EEVEE_NEXT, Workbench to WORKBENCH."""
        _, body = payloads.render_request(send_plan(), scene_facts(engine=engine), "a-1", "p-1")
        assert body["render_engine"] == farm

    @pytest.mark.parametrize('scene, chosen, settings', [
        (dict(file_format='PNG'), 'PNG', {FORMAT: 'PNG'}),
        (dict(file_format='TIFF'), 'TIFF', {FORMAT: 'TIFF'}),
        (dict(file_format='JPEG', jpeg_quality=75), 'JPEG', {FORMAT: 'JPEG', QUALITY: 75}),
        (dict(file_format='JPEG', jpeg_quality=0), 'JPEG', {FORMAT: 'JPEG', QUALITY: 1}),
        (dict(file_format='PNG'), 'JPEG', {FORMAT: 'JPEG', QUALITY: 90}),
        (dict(file_format='OPEN_EXR', color_depth='32'), 'OPEN_EXR', {FORMAT: 'OPEN_EXR', DEPTH: '32'}),
        (dict(file_format='OPEN_EXR_MULTILAYER', color_depth='32'), 'OPEN_EXR_MULTILAYER',
         {FORMAT: 'OPEN_EXR_MULTILAYER', DEPTH: '32'}),
        (dict(file_format='PNG'), 'OPEN_EXR', {FORMAT: 'OPEN_EXR', DEPTH: '16'}),
    ], ids=['png', 'tiff', 'jpeg-own', 'jpeg-quality-0-sent-as-1', 'jpeg-chosen-default', 'exr-own',
            'multilayer-own', 'exr-chosen-default'])
    def test_render_settings_hold_only_output_keys(self, scene, chosen, settings):
        """BA-UP-4 render_settings: the format, plus the scene's JPEG quality (at least 1) or EXR depth when the
        chosen format is the scene's own, else 90 and 16; no samples or resolution keys."""
        _, body = payloads.render_request(send_plan(output_format=chosen), scene_facts(**scene), "a-1", "p-1")
        assert body["render_settings"] == settings

    @pytest.mark.parametrize('job_name, chosen, pattern', [
        ("My Shot! 01", 'PNG', "//render/my_shot_01_####.png"),
        ("--Hero__Cam--", 'JPEG', "//render/hero_cam_####.jpg"),
        ("Plate A", 'OPEN_EXR_MULTILAYER', "//render/plate_a_####.exr"),
        ("Plate A", 'TARGA', "//render/plate_a_####.tga"),
    ])
    def test_output_pattern_uses_the_web_form_slug(self, job_name, chosen, pattern):
        """BA-UP-4 output_file_pattern: //render/<slug>_####<ext>, slug and extensions as render-payload.util.ts."""
        plan = send_plan(job_name=job_name, output_format=chosen)
        _, body = payloads.render_request(plan, scene_facts(file_format=chosen), "a-1", "p-1")
        assert body["output_file_pattern"] == pattern


class TestProjectAndScene:
    def test_new_project_body_leaves_the_version_to_the_manager(self):
        """BA-UP-4 New project: {"name", "renderer": "BLENDER"} only (the manager's default Blender)."""
        assert payloads.project_body(send_plan(project_name="  Shot project ")) == {
            "name": "Shot project", "renderer": "BLENDER"}

    @pytest.mark.parametrize('stem_length, expected_stem', [(8, "shot_010"), (300, "s" * 234)], ids=['short', 'cut'])
    def test_asset_name_is_stem_time_and_tag_cut_to_255(self, stem_length, expected_stem):
        """BA-UP-4 Scene: name = <file stem>-<UTC yyyymmdd-hhmmss>-<4 hex>, cut to 255 characters."""
        stem = "shot_010" if stem_length == 8 else "s" * stem_length
        now = datetime.datetime(2026, 12, 4, 9, 5, 7, tzinfo=datetime.timezone.utc)
        name = payloads.asset_name(f"/projects/{stem}.blend", now=now, tag="3fa9")
        assert name == f"{expected_stem}-20261204-090507-3fa9"
        assert len(name) <= 255

    def test_upload_file_name_is_the_stem_with_blend(self):
        """BA-UP-3: the blend_file part's file name is <file stem>.blend."""
        assert payloads.upload_file_name("C:\\work\\Shot 010.BLEND") == "Shot 010.blend"
