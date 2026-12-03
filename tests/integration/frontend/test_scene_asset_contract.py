# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Frontend-backend contract for scene assets (Blender scenes test 27,
SC-FM-6).

The TypeScript ``Asset`` and ``JobAsset`` (``core/services/asset.service.ts``)
are compared with ``AssetSerializer`` and ``JobAssetSerializer``:

* the field sets: ``Asset`` is the serializer's read fields (the
  write-only ``blend_file`` is absent); ``JobAsset``
  requires the slim scene fields and has the Unreal delivery fields
  optional;
* ``| null`` exactly where the serializer field allows null, and each
  literal union exactly the model's choices (plus ``''`` where blank);
* real API rows match the TS shapes: ``GET /api/assets/`` with a
  ``.blend`` read by the real scene reader (its ``scene_info`` holding
  missing files), a zip waiting for its ``.blend`` and an Unreal asset;
  ``GET /api/jobs/`` with a Blender and an Unreal job.
"""

from __future__ import annotations

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from workers.models import Asset, Job
from workers.serializers.assets import AssetSerializer, JobAssetSerializer

from tests.integration.manager.scene_helpers import SCENES, scene_asset, scene_roots  # noqa: F401
from tests.integration.manager.unreal_helpers import unreal_asset

from ._ffmpeg_contract_helpers import FRONTEND_ROOT
from ._ts_shape_checker import TsShapes

SERVICES = FRONTEND_ROOT / "core" / "services"
# (file, read interface, create interface) of every payload that nests the slim asset.
JOB_PAYLOADS = [
    ("job.service.ts", "Job", "CreateJobRequest"),
    ("tiled-job.service.ts", "TiledJob", "CreateTiledJobRequest"),
    ("animation.service.ts", "Animation", "CreateAnimationRequest"),
]


@pytest.fixture(scope="module")
def ts() -> TsShapes:
    return TsShapes.from_file(SERVICES / "asset.service.ts")


def _read_fields(serializer) -> dict:
    return {name: field for name, field in serializer.fields.items() if not field.write_only}


def _model_literals(name: str) -> set:
    field = Asset._meta.get_field(name)
    return {value for value, _ in field.choices} | ({""} if field.blank else set())


class TestFieldSets:
    """The TS field sets are the serializers' (static)."""

    def test_asset_is_the_serializer_read_fields(self, ts):
        """Test 27, SC-FM-6 (SC-UP-3, SC-AS-2): TS ``Asset`` has exactly ``AssetSerializer``'s read
        fields (the scene fields included), none optional; the write-only ``blend_file`` is absent."""
        fields = ts.fields("Asset")
        serializer = AssetSerializer()

        assert set(fields) == set(_read_fields(serializer))
        assert serializer.fields["blend_file"].write_only and "blend_file" not in fields
        assert [name for name, (_, optional) in fields.items() if optional] == []

    def test_job_asset_is_the_slim_serializer(self, ts):
        """Test 27, SC-FM-6 (SC-UP-9): TS ``JobAsset`` requires exactly the slim scene fields
        (id, name, scene_kind, scene_sha256, scene_size, blend_path) and has exactly the Unreal
        delivery fields optional."""
        fields = ts.fields("JobAsset")
        required = {name for name, (_, optional) in fields.items() if not optional}

        assert required == set(JobAssetSerializer.SCENE_FIELDS)
        assert set(fields) - required == set(JobAssetSerializer.UNREAL_FIELDS)
        assert set(fields) == set(JobAssetSerializer.Meta.fields)

    @pytest.mark.parametrize("filename, read_ts, create_ts", JOB_PAYLOADS)
    def test_job_payloads_nest_job_asset(self, filename, read_ts, create_ts):
        """Test 27, SC-FM-6 (SC-FM-3): jobs, tiled jobs and animations read ``asset`` as the slim
        ``JobAsset``, and their create payloads type ``cycles_feature_set`` as ``CyclesFeatureSet``."""
        shapes = TsShapes.from_file(SERVICES / filename)

        assert shapes.fields(read_ts)["asset"] == ("JobAsset", False)
        assert shapes.fields(create_ts)["cycles_feature_set"] == ("CyclesFeatureSet", True)


@pytest.mark.parametrize("interface, serializer", [
    pytest.param("Asset", AssetSerializer, id="Asset"),
    pytest.param("JobAsset", JobAssetSerializer, id="JobAsset"),
])
def test_nulls_and_choices_match_the_serializer(ts, interface, serializer):
    """Test 27, SC-FM-6: each TS field admits ``null`` exactly where the serializer field allows
    it (``scene_size``, ``scene_info``), and ``source_type``, ``scene_kind`` and ``scene_status``
    name exactly the model's choices, with ``''`` where the column may be blank."""
    read_fields = _read_fields(serializer())
    for name, (ts_type, _) in ts.fields(interface).items():
        field = read_fields[name]
        assert (ts.errors(None, ts_type) == []) == field.allow_null, f"{interface}.{name}"
        if name in ("source_type", "scene_kind", "scene_status"):
            assert ts.literals(ts_type) == _model_literals(name), f"{interface}.{name}"


@pytest.mark.django_db
class TestRealRows:
    """Real API rows match the TS shapes."""

    def test_asset_rows_match_ts_asset(self, ts, admin_client, project, scene_roots):  # noqa: F811
        """Test 27, SC-FM-6: ``GET /api/assets/`` rows match TS ``Asset`` (nested ``SceneInfo`` and
        ``MissingFile``) for a ``.blend`` read by the real reader, a ``choose`` zip and an Unreal
        asset (``null`` ``scene_size`` and ``scene_info``)."""
        upload = SimpleUploadedFile("s45v.blend", (SCENES / "s45v.blend").read_bytes())
        created = admin_client.post(
            "/api/assets/", {"name": "Read", "project": str(project.pk), "blend_file": upload},
            format="multipart",
        )
        assert created.status_code == 201, created.data
        scene_asset(project, "Choose", kind="zip", status="choose", candidates=["a.blend", "b/c.blend"])
        unreal_asset(name="Unreal")

        rows = {row["name"]: row for row in admin_client.get("/api/assets/").json()}

        for name, row in rows.items():
            assert ts.object_errors(row, "Asset", f"$[{name}]") == []
        assert rows["Read"]["scene_status"] == "ready", rows["Read"]["scene_error"]
        assert rows["Read"]["scene_info"]["missing_files"], "the fixture must exercise MissingFile"
        assert rows["Unreal"]["scene_size"] is None and rows["Unreal"]["scene_info"] is None

    def test_job_asset_rows_match_ts_job_asset(self, ts, admin_client, asset):
        """Test 27, SC-FM-6 (SC-UP-9): the ``asset`` of ``GET /api/jobs/`` rows matches TS
        ``JobAsset`` for a Blender job (slim fields) and an Unreal job (delivery fields and a
        nested ``Project``)."""
        for name, job_asset in (("Blender", asset), ("Unreal", unreal_asset(name="UnrealJobAsset"))):
            Job.objects.create(name=name, asset=job_asset, output_file_pattern="frame_####.png")

        rows = {row["name"]: row for row in admin_client.get("/api/jobs/").json()}

        assert set(rows) == {"Blender", "Unreal"}
        for name, row in rows.items():
            assert ts.object_errors(row["asset"], "JobAsset", f"$[{name}].asset") == []
        assert set(rows["Unreal"]["asset"]) == set(JobAssetSerializer.Meta.fields)
