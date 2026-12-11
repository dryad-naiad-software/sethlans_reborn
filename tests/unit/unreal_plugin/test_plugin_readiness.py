# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Readiness of a series and platform of the Unreal plugin (UP-PKG-1, UP-PKG-3; chunk 3 unit test 7)."""
import json
import os
import zipfile
import zlib
from unittest import mock

import pytest

from shared import unreal_plugin_build
from shared.unreal_plugin_build import readiness
from shared.unreal_plugin_build.entries import BadBuild, check_build_zip
from shared.unreal_plugin_build.readiness import check, parse_pins, read_pins
from tests.unit.unreal_plugin._plugin_zip_fakes import sha, zip_with_link

GOOD = {"source_digest": "a" * 64, "zip_sha256": "b" * 64, "run_id": 7}


def test_a_pinned_matching_build_is_ready(world):
    """UP-PKG-3: pin, digest, zip hash and entries all fine."""
    world.add()
    ready = check("5.8", "Win64")
    assert (ready.ready, ready.reason) == (True, None)
    assert ready.info["source_digest"] == world.digest
    assert ready.build_zip


def test_the_committed_pins_file_is_valid():
    """UP-PKG-1: the shipped file reads without error."""
    assert isinstance(read_pins(unreal_plugin_build.pins_file()), dict)


@pytest.mark.parametrize("pinned, fetched", [(False, False), (True, False), (False, True)],
                         ids=["no pin, no zip", "pin, no zip", "zip, no pin"])
def test_without_a_pin_or_a_zip_it_is_not_built(world, pinned, fetched):
    """UP-PKG-3: no pin or no zip file is ``not_built``."""
    if pinned or fetched:
        world.add()
    if not pinned:
        world.pins.clear()
        world.write_pins()
    if not fetched:
        unreal_plugin_build.prebuilt_zip("5.8", "Win64").unlink(missing_ok=True)
    assert check("5.8", "Win64").reason == "not_built"


def test_a_pin_for_another_source_is_a_mismatch(world):
    """UP-PKG-3: the pin's source digest is not the shipped source's."""
    world.add(pin_digest="d" * 64)
    assert check("5.8", "Win64").reason == "source_mismatch"


def _link_in_prebuilt(world):
    data = world.add()
    path = unreal_plugin_build.prebuilt_zip("5.8", "Win64")
    real = path.with_name("real.zip")
    path.rename(real)
    try:
        os.symlink(real, path)
    except (OSError, NotImplementedError):
        pytest.skip("this OS refuses to make a link here")
    return data


BAD = {
    "zip not matching its pin": lambda w: w.add(pin_sha="e" * 64),
    "a changed binary": lambda w: w.add(data=w.build_zip(files_extra={"Binaries/Win64/a.dll": "f" * 64})),
    "a ../x files key": lambda w: w.add(files_extra={"../x": sha(b"x")}),
    "an absolute files key": lambda w: w.add(files_extra={"/etc/x": sha(b"x")}),
    "files key outside Binaries": lambda w: w.add(files_extra={"Source/x.cpp": sha(b"x")}),
    "an unlisted file": lambda w: w.add(extra={"Binaries/Win64/extra.dll": b"x"}),
    "a symlink entry": lambda w: w.add(data=zip_with_link(w.build_zip(), "Binaries/Win64/l.dll")),
    "an entry outside the allowed names": lambda w: w.add(extra={"Source/x.cpp": b"x"}),
    "not a zip": lambda w: w.add(data=b"not a zip"),
    "build digest not the pin's": lambda w: w.add(digest="9" * 64, pin_digest=w.digest),
    "a link under prebuilt": _link_in_prebuilt,
}


@pytest.mark.parametrize("make", list(BAD.values()), ids=list(BAD))
def test_a_build_that_breaks_a_rule_is_bad(world, make):
    """UP-PKG-3: a bad zip, entry, ``files`` key or link is ``bad_build``."""
    make(world)
    ready = check("5.8", "Win64")
    assert (ready.ready, ready.reason, ready.build_zip) == (False, "bad_build", None)


def test_a_build_zip_over_32_mib_is_bad_before_it_is_read(world, monkeypatch):
    """UP-PKG-3: the size from ``lstat`` is checked first."""
    world.add()
    monkeypatch.setattr(readiness, "MAX_BUILD_ZIP", 10)
    assert check("5.8", "Win64").reason == "bad_build"


@pytest.mark.parametrize("error", [zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, ValueError,
                                   RecursionError, zlib.error])
def test_an_unexpected_read_error_is_a_bad_build(world, error):
    """UP-PKG-3: callers of ``check_build_zip`` see only ``BadBuild``."""
    data = world.build_zip()
    with mock.patch("shared.unreal_plugin_build.entries.zipfile.ZipFile.open", side_effect=error("x")):
        with pytest.raises(BadBuild):
            check_build_zip(data, "Win64")


def test_a_bad_reason_is_logged_once(world, mocker):
    """UP-PKG-3: one WARNING per series, platform and reason."""
    world.add(pin_digest="d" * 64)
    warning = mocker.patch.object(readiness.logger, "warning")
    check("5.8", "Win64")
    check("5.8", "Win64")
    assert warning.call_count == 1


@pytest.mark.parametrize("data", [
    [], {"schema": 2, "builds": {}}, {"schema": 1}, {"schema": 1, "builds": {}, "x": 1},
    {"schema": 1, "builds": {"5.9": {}}}, {"schema": 1, "builds": {"5.8": {"Atari": GOOD}}},
    {"schema": 1, "builds": {"5.8": {"Win64": {**GOOD, "run_id": 0}}}},
    {"schema": 1, "builds": {"5.8": {"Win64": {**GOOD, "run_id": True}}}},
    {"schema": 1, "builds": {"5.8": {"Win64": {**GOOD, "zip_sha256": "B" * 64}}}},
    {"schema": 1, "builds": {"5.8": {"Win64": {**GOOD, "extra": 1}}}},
], ids=lambda d: json.dumps(d)[:40])
def test_a_malformed_pins_file_is_refused(data):
    """UP-PKG-1: schema, series, platform and the three pin fields are checked."""
    with pytest.raises(ValueError):
        parse_pins(data)


def test_a_malformed_pins_file_means_nothing_is_ready(world, mocker):
    """UP-PKG-1: every platform is ``not_built`` and one ERROR is logged."""
    world.add()
    (world.root / "unreal_plugin" / "prebuilt-pins.json").write_text("{", encoding="utf-8")
    error = mocker.patch.object(readiness.logger, "error")
    assert check("5.8", "Win64").reason == "not_built"
    assert check("5.8", "Linux").reason == "not_built"
    assert error.call_count == 1
