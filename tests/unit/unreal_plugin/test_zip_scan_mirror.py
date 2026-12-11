# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/zip_scan.py`` agrees with the worker's pre-check and pre-scan, rule by rule (UP-ZIP-3, UP-ZIP-5, test 13)."""
import io

import pytest

from shared.archive_rules import zip_precheck as original_precheck
from shared.archive_rules import zip_scan as original_scan
from shared.archive_rules.errors import UnsafeArchiveError
from tests._unreal_zip_cases import CASES, MIB, fake_zip, precheck_blobs

BIG = 256 * 1024 ** 3


def _scan_outcome(scan, specs, limit, with_reason):
    try:
        result = scan(fake_zip(specs), limit or BIG)
    except (UnsafeArchiveError, ValueError) as exc:
        return "refused", (exc.reason, exc.entry) if with_reason else exc.entry
    return "ok", [(e.relpath, e.is_dir) for e in result.entries], result.total_uncompressed, result.total_compressed


@pytest.mark.parametrize("rule", sorted(CASES))
def test_scan_agrees_with_the_worker_rule_by_rule(plugin, rule):
    """UP-ZIP-5: each rule's cases are accepted or refused as the worker's ``scan`` does, with the same entry
    and (apart from the name rules' wording) the same reason; the table says what each case should do."""
    mirror = plugin.core("zip_scan").scan
    for specs, refused, limit in CASES[rule]:
        ours = _scan_outcome(mirror, specs, limit, rule != "names")
        theirs = _scan_outcome(original_scan.scan, specs, limit, rule != "names")
        assert ours == theirs, [spec.name for spec in specs]
        assert (ours[0] == "refused") == refused, [spec.name for spec in specs]


def test_the_entry_count_limit_agrees_with_the_worker(plugin, monkeypatch):
    """UP-ZIP-5: more entries than the limit is refused by both (limit lowered to keep the case small)."""
    module = plugin.core("zip_scan")
    monkeypatch.setattr(module, "MAX_ENTRIES", 2)
    monkeypatch.setattr(original_scan, "MAX_ENTRIES", 2)
    specs = [CASES["modes"][6][0][0]] * 3
    ours, theirs = (_scan_outcome(fn, specs, None, True) for fn in (module.scan, original_scan.scan))
    assert ours == theirs and ours[0] == "refused"


def _precheck_outcome(call, data):
    try:
        result = call(data)
    except (UnsafeArchiveError, ValueError) as exc:
        return "refused", exc.reason
    return "ok", (result.entries, result.cd_size, result.cd_offset, result.zip64)


def test_precheck_agrees_with_the_worker_on_every_broken_record(plugin, tmp_path):
    """UP-ZIP-5: the End Of Central Directory records are accepted or refused as the worker's ``precheck`` does,
    with the same reason, before any ``ZipFile`` is made."""
    mirror = plugin.core("zip_scan").precheck
    for name, data in precheck_blobs().items():
        path = tmp_path / "x.zip"
        path.write_bytes(data)
        ours = _precheck_outcome(lambda blob: mirror(io.BytesIO(blob), len(blob)), data)
        theirs = _precheck_outcome(lambda _blob: original_precheck.precheck(path), data)
        assert ours == theirs, name
        assert ours[0] == ("ok" if name in ("good", "empty", "comment", "zip64", "zip64 extra data", "junk in front")
                           else "refused"), name


def test_precheck_counts_headers_beyond_the_limit_as_the_worker_does(plugin, tmp_path, monkeypatch):
    """UP-ZIP-5: a directory with more headers than the limit is refused whatever it declares."""
    module = plugin.core("zip_scan")
    monkeypatch.setattr(module, "MAX_ENTRIES", 1)
    monkeypatch.setattr(original_precheck, "MAX_ENTRIES", 1)
    data = precheck_blobs()["good"]
    path = tmp_path / "x.zip"
    path.write_bytes(data)
    ours = _precheck_outcome(lambda blob: module.precheck(io.BytesIO(blob), len(blob)), data)
    theirs = _precheck_outcome(lambda _blob: original_precheck.precheck(path), data)
    assert ours == theirs and ours[0] == "refused"


def test_the_limits_are_the_workers(plugin):
    """UP-ZIP-5: the mirror's numbers and record layouts are the worker's, so the cases above are not a sample."""
    mirror = plugin.core("zip_scan")
    assert (mirror.MAX_ENTRIES, mirror.MAX_CD_BYTES) == (original_precheck.MAX_ENTRIES, original_precheck.MAX_CD_BYTES)
    assert (mirror.ENTRY_RATIO_LIMIT, mirror.ENTRY_RATIO_MIN_BYTES, mirror.TOTAL_RATIO_LIMIT) == (
        original_scan.ENTRY_RATIO_LIMIT, original_scan.ENTRY_RATIO_MIN_BYTES, original_scan.TOTAL_RATIO_LIMIT)
    assert tuple(mirror.ALLOWED_METHODS) == tuple(original_scan.ALLOWED_METHODS)
    for name in ("_EOCD", "_LOC64", "_EOCD64", "_CDH"):
        assert getattr(mirror, name).format == getattr(original_precheck, name).format, name
    for name in ("_EOCD_SIG", "_LOC64_SIG", "_EOCD64_SIG", "_CDH_SIG", "_MAX_COMMENT"):
        assert getattr(mirror, name) == getattr(original_precheck, name), name
    assert mirror.DEFAULT_MAX_UNCOMPRESSED == 256 * 1024 ** 3 and MIB == mirror.ENTRY_RATIO_MIN_BYTES
