# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A zip the plugin writes passes the worker's checks and its safe extraction (UP-ZIP-1..3, test 18)."""
import hashlib
import os
import zipfile

import pytest
from sethlans_worker_agent.project_archive.safe_extract import OpenedArchive, extract_zip

from shared.archive_rules import zip_precheck, zip_scan

LIMIT = 256 * 1024 ** 3
MIB = 1024 * 1024
KEPT = {"Shot/Shot.uproject", "Shot/Content/Maps/Main.umap", "Shot/Content/zeros.bin", "Shot/Content/Old.txt",
        "Shot/Plugins/Fab/Fab.uplugin", "Shot/Plugins/Fab/Source/a.cpp", "Shot/.gitignore"}


def _touch(root, rel, data=b"x"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "Shot"
    for rel in ("Shot.uproject", "Content/Maps/Main.umap", "Plugins/Fab/Fab.uplugin", "Plugins/Fab/Source/a.cpp", ".gitignore",
                "Saved/Logs/x.log", "Intermediate/Build/y.obj", "DerivedDataCache/z.ddp", ".git/config", ".vs/s.suo",
                "Plugins/Fab/Intermediate/o.obj", "Plugins/Fab/Saved/s.log", "Plugins/SethlansUnreal/SethlansUnreal.uplugin",
                "Plugins/SethlansUnreal/Binaries/b.dll"):
        _touch(root, rel)
    _touch(root, "Content/zeros.bin", b"\0" * (2 * MIB))
    os.utime(_touch(root, "Content/Old.txt"), (157766400, 157766400))  # 1975
    return root


@pytest.fixture
def write(plugin, tmp_path):
    share = tmp_path / "share"
    share.mkdir()

    def run(root):
        walk = plugin.core("project_walk").walk(str(root))
        return walk, plugin.core("zip_writer").write(walk, str(share), "sethlans-uploads", "Shot")
    run.share = share
    return run


def test_a_zip_of_a_project_passes_the_workers_checks_and_extraction(plugin, project, write, tmp_path, monkeypatch):
    """UP-ZIP-1..3: the skip list holds; the worker's pre-check, pre-scan and safe extraction take the zip (data
    descriptors, dates before 1980); the file of zeros is stored and a small file stays deflated (the total limit is
    lowered to 50 because the ratio of zeros depends on the zlib build); the hash is the file's SHA-256."""
    monkeypatch.setattr(plugin.core("zip_writer"), "TOTAL_RATIO_LIMIT", 50)
    walk, written = write(project)
    path = write.share / written.archive_path
    assert walk.findings == ()
    zip_precheck.precheck(path)
    assert written.sha256 == hashlib.sha256(path.read_bytes()).hexdigest() and written.size == path.stat().st_size
    with zipfile.ZipFile(path) as zf:
        zip_scan.scan(zf, LIMIT)
        assert {info.filename for info in zf.infolist()} == KEPT
        assert zf.getinfo("Shot/Content/zeros.bin").compress_type == zipfile.ZIP_STORED
        assert zf.getinfo("Shot/Shot.uproject").compress_type == zipfile.ZIP_DEFLATED
        assert zf.getinfo("Shot/Content/Old.txt").date_time == (1980, 1, 1, 0, 0, 0)
    with OpenedArchive(path, LIMIT) as archive:
        assert archive.scan.total_uncompressed == sum(entry.size for entry in walk.entries)
    result = extract_zip(path, tmp_path / "out", LIMIT)
    assert {record.relpath for record in result.files} == KEPT
    assert (tmp_path / "out" / "Shot" / "Content" / "zeros.bin").stat().st_size == 2 * MIB
    assert not (tmp_path / "out" / "Shot" / "Saved").exists()
