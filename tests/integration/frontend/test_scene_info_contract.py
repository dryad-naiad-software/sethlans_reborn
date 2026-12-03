# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Frontend-backend contract for the scene's own settings (Blender scenes
test 27, SC-FM-6; the payload keys of SC-FM-3).

``core/services/scene-info.types.ts`` is read as text (``_ts_shape_checker``)
and compared with the manager's own definitions:

* ``SceneInfo`` has exactly the keys of the reply check's ``SCHEMA``
  (``services/scene_info/reply.py``), and admits ``null`` exactly where
  the schema's check of that key accepts ``None``;
* ``MissingFile`` has exactly the keys the schema's ``missing_files``
  check demands;
* the literal unions name exactly the manager's values (engine choices,
  feature sets, missing-file kinds, scene status and kind, and the job's
  ``CyclesFeatureSet`` with ``SCENE``);
* the ``render_settings`` keys the create form sends
  (``features/projects/scene-prefill.util.ts``) are the manager's
  ``RenderSettings`` keys.

No database: the checks are static.
"""

from __future__ import annotations

import re

import pytest

from workers.constants import CyclesFeatureSet, RenderEngine, RenderSettings
from workers.constants_scene import SceneKind, SceneStatus
from workers.services.scene_info import reply

from ._ffmpeg_contract_helpers import FRONTEND_ROOT
from ._ts_shape_checker import TsShapes

SCENE_INFO_TS = FRONTEND_ROOT / "core" / "services" / "scene-info.types.ts"
PREFILL_TS = FRONTEND_ROOT / "features" / "projects" / "scene-prefill.util.ts"

# The form's key constants and the manager's RenderSettings attribute each must equal.
FORM_KEYS = {
    "CYCLES_SAMPLES_KEY": RenderSettings.SAMPLES,
    "EEVEE_SAMPLES_KEY": RenderSettings.EEVEE_SAMPLES,
    "RESOLUTION_X_KEY": RenderSettings.RESOLUTION_X,
    "RESOLUTION_Y_KEY": RenderSettings.RESOLUTION_Y,
    "PERCENTAGE_KEY": RenderSettings.RESOLUTION_PERCENTAGE,
}


@pytest.fixture(scope="module")
def ts() -> TsShapes:
    return TsShapes.from_file(SCENE_INFO_TS)


def _accepts_none(check) -> bool:
    try:
        check(None)
    except reply.BadReply:
        return False
    return True


def test_scene_info_keys_and_nulls_match_the_reply_schema(ts):
    """Test 27, SC-FM-6: TS ``SceneInfo`` has exactly the keys of the manager's reply ``SCHEMA``,
    none optional, and admits ``null`` exactly where the schema's check of the key accepts ``None``
    (e.g. ``cycles_samples`` nullable, ``scene_count`` and the lists not)."""
    fields = ts.fields("SceneInfo")

    assert set(fields) == set(reply.SCHEMA)
    assert [name for name, (_, optional) in fields.items() if optional] == []
    for key, check in reply.SCHEMA.items():
        ts_nullable = ts.errors(None, fields[key][0]) == []
        assert ts_nullable == _accepts_none(check), f"SceneInfo.{key}: TS null={ts_nullable}"


def test_missing_file_keys_are_the_ones_the_schema_demands(ts):
    """Test 27, SC-FM-6: an entry built from exactly the TS ``MissingFile`` keys passes the
    schema's ``missing_files`` check, which accepts no other key set."""
    fields = ts.fields("MissingFile")
    entry = {key: "image" if key == "kind" else "x" for key in fields}

    assert reply.SCHEMA["missing_files"]([entry]) == [entry]
    assert [name for name, (_, optional) in fields.items() if optional] == []


@pytest.mark.parametrize("alias, values", [
    pytest.param("SceneEngineChoice", reply.ENGINE_CHOICES, id="engine_choice"),
    pytest.param("SceneFeatureSet", reply.FEATURE_SETS, id="scene-feature-set"),
    pytest.param("MissingFileKind", reply.FILE_KINDS, id="missing-file-kind"),
    pytest.param("SceneStatus", SceneStatus.values, id="scene_status"),
    pytest.param("SceneKind", SceneKind.values, id="scene_kind"),
    pytest.param("CyclesFeatureSet", CyclesFeatureSet.values, id="job-cycles_feature_set-with-SCENE"),
])
def test_scene_unions_name_the_manager_values(ts, alias, values):
    """Test 27, SC-FM-6 (SC-FM-3 for ``CyclesFeatureSet``, which must hold ``SCENE``): each TS
    union names exactly the manager's values."""
    assert ts.literals(alias) == set(values)


def test_scene_engine_choices_are_job_render_engines(ts):
    """Test 27, SC-FM-2/SC-FM-6: the form opens with the scene's ``engine_choice`` as the job's
    ``render_engine``, so every choice is a ``RenderEngine`` value the job create accepts."""
    assert ts.literals("SceneEngineChoice") <= set(RenderEngine.values)


def test_form_render_settings_keys_are_the_manager_keys():
    """Test 27, SC-FM-3: the samples keys (Cycles ``cycles.samples``, Eevee
    ``RenderSettings.EEVEE_SAMPLES``) and the resolution keys the form puts in
    ``render_settings`` are the manager's ``RenderSettings`` keys."""
    source = PREFILL_TS.read_text(encoding="utf-8")
    consts = dict(re.findall(r"^(?:export\s+)?const\s+(\w+)\s*=\s*'([^']*)';", source, re.MULTILINE))

    assert {name: consts.get(name) for name in FORM_KEYS} == FORM_KEYS
