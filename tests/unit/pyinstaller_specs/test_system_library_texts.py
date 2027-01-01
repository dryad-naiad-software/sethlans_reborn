# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Linux bundle carries the licence texts of the build machine's libraries in it (issue #909).

dpkg's answer and the two folders are made up, so this runs on every system.
"""
from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from .conftest import SPEC_DIR

LIB = "/lib/x86_64-linux-gnu"
ANSWER = f"""\
zlib1g:amd64: {LIB}/libz.so.1
diversion by other from: /usr{LIB}/libtwo.so.2
libkrb5-3:amd64, other:amd64: /usr{LIB}/libkrb5.so.3
libk5crypto3:amd64: /usr{LIB}/libk5crypto.so.3
notext:amd64: /usr{LIB}/libnotext.so.1
"""


@pytest.fixture
def texts(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SPEC_DIR))
    import system_library_texts as module
    monkeypatch.setattr(module, "DOC", tmp_path / "doc")
    monkeypatch.setattr(module, "COMMON", tmp_path / "common")
    monkeypatch.setattr(module, "shutil", SimpleNamespace(which=lambda name: f"/usr/bin/{name}"))
    for package, text in {"zlib1g": "zlib's licence", "libkrb5-3": "MIT; see /usr/share/common-licenses/GPL-2.",
                          "libk5crypto3": "MIT; see /usr/share/common-licenses/GPL-2."}.items():
        (tmp_path / "doc" / package).mkdir(parents=True)
        (tmp_path / "doc" / package / "copyright").write_text(text)
    (tmp_path / "common").mkdir()
    (tmp_path / "common" / "GPL-2").write_text("text of the GPL 2")
    return module


def sections(module, *names):
    return module.library_sections({f"/usr{LIB}/{name}": name for name in names}, lambda path: path.read_text())


def test_each_text_comes_once_with_the_common_licence_it_names(texts, monkeypatch):
    """#909: one call; zlib is known to dpkg without /usr; what has no package or no text is left for the log."""
    calls = []
    monkeypatch.setattr(texts.subprocess, "run", lambda command, **_: (
        calls.append(command) or SimpleNamespace(stdout=ANSWER, returncode=1)))

    found, left = sections(texts, "libz.so.1", "libkrb5.so.3", "libk5crypto.so.3", "libnotext.so.1", "libown.so.1")

    assert [command[:2] for command in calls] == [["/usr/bin/dpkg-query", "-S"]]
    assert sorted(found) == [
        ("GPL-2 (common licence named above)", "text of the GPL 2"),
        ("libk5crypto3, libkrb5-3 (system library)", "MIT; see /usr/share/common-licenses/GPL-2."),
        ("zlib1g (system library)", "zlib's licence")]
    assert left == {"libnotext.so.1", "libown.so.1"}


@pytest.mark.parametrize("trouble", ["no dpkg", "dpkg hangs"])
def test_without_an_answer_every_library_stays_in_the_log(texts, monkeypatch, trouble):
    """#909: another Linux, macOS or Windows builds as before."""
    def run(command, **_):
        raise subprocess.TimeoutExpired(command, 60)
    monkeypatch.setattr(texts.subprocess, "run", run)
    if trouble == "no dpkg":
        monkeypatch.setattr(texts, "shutil", SimpleNamespace(which=lambda _: None))
    assert sections(texts, "libz.so.1") == ([], {"libz.so.1"})
