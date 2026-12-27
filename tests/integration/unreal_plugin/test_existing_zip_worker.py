# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The plugin's check of an existing zip agrees with the worker's (UP-ZIP-5, test 19)."""
import hashlib
import zipfile

import pytest
from sethlans_worker_agent.project_archive.safe_extract import OpenedArchive

from shared.archive_rules import zip_precheck
from shared.archive_rules.errors import UnsafeArchiveError
from tests._unreal_zip_cases import CASES, Spec, precheck_blobs, real_zip

LIMIT = 256 * 1024 ** 3
BUILDABLE = [(rule, specs, refused) for rule, cases in CASES.items() for specs, refused, limit in cases
             if limit is None and all(spec.real for spec in specs)]


@pytest.fixture
def share(tmp_path):
    folder = tmp_path / "share"
    folder.mkdir()
    return folder


@pytest.fixture
def check(plugin, share):
    def run(data, jobs=(), hash_file=False):
        path = share / "x.zip"
        path.write_bytes(data)
        return plugin.core("zip_check").check(str(path), str(share), "Shot", list(jobs), hash_file=hash_file)
    return run


def _job(plugin, **changes):
    values = dict(index=0, name="J", enabled=True, map_path="/Game/Maps/Main.Main", sequence_path="/Game/Seq/S.S",
                  config_mode="preset", preset_path="/Game/P.P", has_audio_output=True, graph_problem="")
    return plugin.core("facts").JobFacts(**{**values, **changes})


def _zip_of(*names):
    return real_zip([Spec(name) for name in names])


def _worker_refuses(share):
    try:
        with OpenedArchive(share / "x.zip", LIMIT):
            return False
    except UnsafeArchiveError:
        return True


def test_a_good_zip_is_accepted_with_its_uproject_and_the_worker_takes_it(plugin, check, share):
    """UP-ZIP-5: ``uproject_path`` and ``root`` from the zip; every job's packages found; the hash is the file's."""
    data = _zip_of("Shot/Shot.uproject", "Shot/Content/Maps/Main.umap", "Shot/Content/Seq/S.uasset", "Shot/Content/P.uasset")
    checked = check(data, [_job(plugin)], hash_file=True)
    assert (checked.uproject_path, checked.root) == ("Shot/Shot.uproject", "Shot")
    assert [item.code for item in checked.findings] == ["UP-PF-N2"]
    assert checked.sha256 == hashlib.sha256(data).hexdigest() and not _worker_refuses(share)


def test_too_many_declared_entries_are_refused_before_a_zipfile_is_made(check, share, monkeypatch):
    """UP-ZIP-5: the declared entry count is read from the End Of Central Directory first; the worker refuses it too."""
    def boom(*args, **kwargs):
        raise AssertionError("ZipFile was made")

    data = precheck_blobs()["too many declared"]
    monkeypatch.setattr(zipfile, "ZipFile", boom)
    checked = check(data)
    assert [item.code for item in checked.findings] == ["UP-ZIP-E7"] and "200001" in checked.findings[0].text
    with pytest.raises(UnsafeArchiveError):
        zip_precheck.precheck(share / "x.zip")


@pytest.mark.parametrize(("rule", "specs", "refused"), BUILDABLE,
                         ids=[f"{rule}-{n}" for n, (rule, _s, _r) in enumerate(BUILDABLE)])
def test_every_zip_scan_rule_case_is_refused_as_the_worker_refuses_it(check, share, rule, specs, refused):
    """UP-ZIP-5 (E7): the real zips of each rule's cases are refused or accepted as the worker's pre-scan does."""
    found = {item.code for item in check(real_zip(specs)).findings}
    assert ("UP-ZIP-E7" in found) == refused == _worker_refuses(share)
