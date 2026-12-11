# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/zip_check.py``: an existing zip on the share, checked as the worker would (UP-ZIP-5, UP-PF-W7, UP-PF-N2)."""
import hashlib
import os
import threading
import time

import pytest

from tests._unreal_zip_cases import Spec, folder, real_zip

GOOD = ["Shot/Shot.uproject", "Shot/Content/Maps/Main.umap", "Shot/Content/Seq/S0.uasset", "Shot/Content/Presets/P.uasset"]


@pytest.fixture
def share(tmp_path):
    folder_ = tmp_path / "share"
    folder_.mkdir()
    return folder_


@pytest.fixture
def run(plugin, share):
    """``run(names, **changes)`` writes a zip of those names to the share and checks it for one job."""
    def check(names=GOOD, jobs=None, stem="Shot", zip_name="x.zip", data=None, **kwargs):
        path = share / zip_name
        path.write_bytes(real_zip([folder(n) if n.endswith("/") else Spec(n) for n in names]) if data is None else data)
        job = plugin.core("facts").JobFacts(
            0, "J", True, "/Game/Maps/Main.Main", "/Game/Seq/S0.S0", "preset", "/Game/Presets/P.P", True)
        return plugin.core("zip_check").check(str(path), str(share), stem, [job] if jobs is None else jobs, **kwargs)
    return check


def _codes(checked):
    return {item.code: item for item in checked.findings}


def test_a_good_zip_gives_its_uproject_root_and_a_note_with_its_name(run):
    """UP-ZIP-5, UP-PF-N2: the ``.uproject`` and its folder; the note names the zip; no hash unless asked."""
    checked = run()
    assert (checked.uproject_path, checked.root, checked.sha256) == ("Shot/Shot.uproject", "Shot", "")
    assert [(item.level, item.code) for item in checked.findings] == [("note", "UP-PF-N2")]
    assert checked.findings[0].text.startswith("The farm gets x.zip, last changed ")
    assert checked.findings[0].text.endswith(". Changes saved since then are not in it.")


def test_the_note_date_is_local_time_to_the_minute(plugin, share, run):
    """UP-PF-N2: ``YYYY-MM-DD HH:MM`` of the zip's modification time."""
    path = share / "x.zip"
    path.write_bytes(real_zip([Spec("Shot.uproject")]))
    stamp = 1_622_548_800
    os.utime(path, (stamp, stamp))
    checked = plugin.core("zip_check").check(str(path), str(share), "Shot", [])
    assert time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp)) in checked.findings[0].text
    assert (checked.uproject_path, checked.root) == ("Shot.uproject", "")


def test_a_zip_of_another_project_warns(run):
    """UP-PF-W7: the stem of the zip's ``.uproject`` differs from the open project's."""
    found = _codes(run(stem="Other"))["UP-PF-W7"]
    assert (found.level, found.text) == ("warning", "The zip holds project Shot, not the open project Other.")


@pytest.mark.parametrize(("names", "has"), [
    (["Shot/Content/a.txt"], []),
    (["Shot/Shot.uproject", "Shot/Other.uproject"], ["Shot/Shot.uproject", "Shot/Other.uproject"]),
    (["a/b/c/d/Shot.uproject"], []),
    (["Shot/shot.UPROJECT"], ["Shot/shot.UPROJECT: "]),
    (["Shot/Shot.uproject", "Shot/1Bad.uproject"], None),
], ids=["none", "two", "too-deep", "wrong-case-suffix", "one-good-one-unusable"])
def test_exactly_one_usable_uproject_at_depth_1_to_3(run, names, has):
    """UP-ZIP-5 (E8): none, several, deeper than 3 or not passing ``validate_uproject_relpath`` is the error naming
    what the zip has; one good one beside an unusable one is accepted."""
    checked = run(names)
    if has is None:
        assert checked.uproject_path == "Shot/Shot.uproject" and "UP-ZIP-E8" not in _codes(checked)
        return
    found = _codes(checked)["UP-ZIP-E8"]
    assert found.text == "The zip must hold exactly one .uproject at depth 1 to 3; it has:"
    assert all(any(item.startswith(want) for item in found.items) for want in has)
    assert (checked.uproject_path, checked.root) == ("", "")


def test_a_job_package_missing_from_the_zip_is_one_error_per_path(plugin, run):
    """UP-ZIP-5 (E9): the map, sequence and preset of every job; a path shared by jobs is listed once; paths outside
    ``/Game`` are not checked."""
    facts = plugin.core("facts")
    jobs = [facts.JobFacts(0, "A", True, "/Game/Maps/Gone.Gone", "/Game/Seq/S0.S0", "graph", "/Game/Presets/P.P", True),
            facts.JobFacts(1, "B", True, "/Game/Maps/Gone.Gone", "/Game/Seq/Lost.Lost", "preset", "/Plugin/X/Y.Y", True)]
    found = [item.text for item in run(jobs=jobs).findings if item.code == "UP-ZIP-E9"]
    assert found == ["The zip has no /Game/Maps/Gone; it may be older than the project.",
                     "The zip has no /Game/Seq/Lost; it may be older than the project."]


def test_packages_are_found_by_folded_name_and_either_extension(run):
    """UP-ZIP-5 (E9): ``Content/<path>.umap`` or ``.uasset`` below the ``.uproject``'s folder, letter case ignored."""
    names = ["Shot/Shot.uproject", "Shot/content/MAPS/main.UMAP", "Shot/Content/Seq/s0.uasset",
             "Shot/Presets/Content/Presets/P.uasset"]
    assert "UP-ZIP-E9" in {item.code for item in run(names).findings}  # the preset is not below Shot/Content
    assert [item.text for item in run(names[:3] + ["Shot/Content/Presets/p.UASSET"]).findings
            if item.code == "UP-ZIP-E9"] == []


def test_text_assets_count_as_packages(run):
    """UP-ZIP-5 (v1.12): ``.utxtmap`` and ``.utxt`` are the text forms of ``.umap`` and ``.uasset``."""
    names = ["Shot/Shot.uproject", "Shot/Content/Maps/Main.utxtmap", "Shot/Content/Seq/S0.utxt", "Shot/Content/Presets/P.utxt"]
    assert [item.code for item in run(names).findings] == ["UP-PF-N2"]


def test_a_file_that_is_not_the_one_checked_inside_the_share_is_e11(plugin, share, run, monkeypatch):
    """UP-PF-E11 (v1.12): after the open, the file must be the one at the real path checked inside the share
    (``samestat``); a swap in between is refused."""
    monkeypatch.setattr(os.path, "samestat", lambda a, b: False)
    assert [item.code for item in run().findings] == ["UP-PF-E11"]


def test_anything_but_a_regular_file_is_refused_before_it_is_opened(plugin, share, monkeypatch):
    """UP-ZIP-5 (v1.12): the ``lstat`` decides (a FIFO would block the open); here a folder named like a zip."""
    (share / "x.zip").mkdir()
    monkeypatch.setattr(os, "open", lambda *a, **k: pytest.fail("opened"))
    found = _codes(plugin.core("zip_check").check(str(share / "x.zip"), str(share), "Shot", []))["UP-ZIP-E7"]
    assert found.text == "The zip cannot be used by the farm: the file is not a regular file."


def test_a_zip_outside_the_share_folder_is_the_e11_error(plugin, share, tmp_path, run):
    """UP-PF-E11: the real path of the zip must lie inside the share folder (the pre-flight's check is lexical)."""
    outside = tmp_path / "out.zip"
    outside.write_bytes(real_zip([Spec("Shot/Shot.uproject")]))
    checked = plugin.core("zip_check").check(str(outside), str(share), "Shot", [])
    assert [(item.code, item.text) for item in checked.findings] == [
        ("UP-PF-E11", f"Pick a zip inside the share folder {share}.")]


@pytest.mark.parametrize("data", [b"not a zip" * 20, b"", None], ids=["garbage", "empty", "missing"])
def test_a_zip_that_cannot_be_read_is_e7(plugin, share, data):
    """UP-ZIP-5 (E7): garbage, an empty file or a file that is not there; no local path or OS text in the finding."""
    path = share / "x.zip"
    if data is not None:
        path.write_bytes(data)
    found = _codes(plugin.core("zip_check").check(str(path), str(share), "Shot", []))["UP-ZIP-E7"]
    assert found.text.startswith("The zip cannot be used by the farm: ") and str(share) not in found.text


def test_a_link_is_not_followed(plugin, share, tmp_path):
    """UP-ZIP-5: the zip is opened without following a link, so a link inside the share is E7 (skipped without rights)."""
    real = share / "real.zip"
    real.write_bytes(real_zip([Spec("Shot/Shot.uproject")]))
    try:
        os.symlink(real, share / "link.zip")
    except OSError as exc:
        pytest.skip(f"no symlink rights here: {exc}")
    # the real path of the link is inside the share, so only the open itself refuses it
    found = _codes(plugin.core("zip_check").check(str(share / "link.zip"), str(share), "Shot", []))
    assert "UP-ZIP-E7" in found or "UP-PF-E11" in found


def test_the_hash_is_made_only_when_asked_and_only_for_a_good_zip(plugin, run, share, monkeypatch):
    """UP-ZIP-5: ``sha256`` only with ``hash_file`` (in ``send``), reported every 8 MiB (lowered); none for a zip with
    errors; cancel is checked between chunks."""
    monkeypatch.setattr(plugin.core("zip_check"), "PROGRESS_EVERY", 100)
    calls = []
    checked = run(hash_file=True, progress=lambda done, total: calls.append((done, total)))
    assert checked.sha256 == hashlib.sha256((share / "x.zip").read_bytes()).hexdigest()
    assert calls and calls[-1][1] == (share / "x.zip").stat().st_size
    assert run(["Shot/Content/a.txt"], hash_file=True).sha256 == ""
    event = threading.Event()
    event.set()
    with pytest.raises(plugin.core("errors").Cancelled):
        run(hash_file=True, cancel=event)
