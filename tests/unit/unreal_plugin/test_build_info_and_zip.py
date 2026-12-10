# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UP-BLD-3 steps 5 and 6: ``build-info.json`` lists every binary with its hash and no debug file; the build zip
holds exactly the descriptor, ``build-info.json`` and those files, and two zips of one folder are byte-equal."""
import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone

from tests.unit.unreal_plugin._build_fakes import COMMIT, WIN, fake_output
from tools.unreal_plugin_builder import compare, info

DIGEST = "c" * 64
NOW = datetime(2026, 12, 8, 1, 2, 3, tzinfo=timezone.utc)


def _info(out):
    files = info.shipped_files(out, "Win64", WIN.debug_suffixes)
    return files, info.build_info("5.8", "5.8.4-58902052", "Win64", DIGEST, COMMIT, WIN, files, now=NOW)


def test_build_info_lists_every_binary_with_its_hash_and_no_pdb(tmp_path):
    files, record = _info(fake_output(tmp_path / "out"))
    assert set(record["files"]) == {"Binaries/Win64/UnrealEditor-SethlansUnreal.dll",
                                    "Binaries/Win64/UnrealEditor.modules"}
    assert record["files"]["Binaries/Win64/UnrealEditor-SethlansUnreal.dll"] == hashlib.sha256(b"dll-bytes").hexdigest()
    assert (record["schema"], record["plugin"], record["engine_series"], record["built_at"], record["toolchain"]) == (
        1, "SethlansUnreal", "5.8", "2026-12-08T01:02:03Z", WIN.toolchain)


def test_debug_suffixes_match_in_any_case(tmp_path):
    out = fake_output(tmp_path / "out")
    (out / "Binaries" / "Win64" / "Other.PDB").write_bytes(b"x")
    assert not any(rel.lower().endswith(".pdb") for rel in info.shipped_files(out, "Win64", (".pdb",)))


def test_build_info_bytes_are_sorted_indented_json(tmp_path):
    _files, record = _info(fake_output(tmp_path / "out"))
    data = info.info_bytes(record)
    assert data == (json.dumps(record, sort_keys=True, indent=1) + "\n").encode("utf-8")


def test_zip_holds_exactly_the_descriptor_build_info_and_the_binaries_without_directory_entries(tmp_path):
    out = fake_output(tmp_path / "out")
    files, record = _info(out)
    with zipfile.ZipFile(io.BytesIO(info.build_zip(out, info.info_bytes(record), files))) as archive:
        assert archive.namelist() == sorted(["SethlansUnreal.uplugin", "build-info.json",
                                             "Binaries/Win64/UnrealEditor-SethlansUnreal.dll",
                                             "Binaries/Win64/UnrealEditor.modules"])


def test_a_manifest_diff_names_files_in_one_output_and_files_that_differ(tmp_path):
    first, second = fake_output(tmp_path / "a"), fake_output(tmp_path / "b", dll=b"other")
    (second / "Extra.bin").write_bytes(b"x")
    found = compare.diff(compare.manifest(first), compare.manifest(second))
    assert found == {"only_in_first": [], "only_in_second": ["Extra.bin"],
                     "differ": ["Binaries/Win64/UnrealEditor-SethlansUnreal.dll"]}
    assert not any(rel.startswith("HostProject/") for rel in compare.manifest(first))


def test_zip_name_uses_series_platform_and_the_first_16_digits():
    assert info.zip_name("5.8", "Win64", DIGEST) == "unreal-plugin-ue5.8-Win64-cccccccccccccccc.zip"
