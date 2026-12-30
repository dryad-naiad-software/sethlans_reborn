# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The manager bundle ships FFmpeg with its licence files, or is not built (issue #835).

``ffmpeg_files.py`` is plain Python, so it runs here; ``manager.spec`` itself is read with ``ast``.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from tests.unit._fetched_ffmpeg import pin, put_fetched_ffmpeg
from workers.services.parts_check.ffmpeg_download_pkg.installed import INSTALLED_FFMPEG_FOLDER

from .conftest import ALL_SPECS, REPO_ROOT, SPEC_DIR

LICENCE = Path("packaging") / "licenses" / "ffmpeg" / "COPYING.GPLv3"


@pytest.fixture
def entries(monkeypatch):
    monkeypatch.setattr(sys, "path", [str(SPEC_DIR), *sys.path])
    monkeypatch.delitem(sys.modules, "ffmpeg_files", raising=False)
    from ffmpeg_files import ffmpeg_entries
    return ffmpeg_entries


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project root after ``tools/fetch_ffmpeg.py``."""
    fetched = tmp_path / ".venv-build" / "ffmpeg"
    put_fetched_ffmpeg(fetched)
    pin(monkeypatch, fetched)
    (fetched / "NOTICE.txt").write_text("notice")
    (tmp_path / LICENCE).parent.mkdir(parents=True)
    (tmp_path / LICENCE).write_text("licence")
    return tmp_path


def test_program_licence_and_notice_go_where_the_manager_looks(entries, project):
    """#835 A-6: all three land in the folder of the installed FFmpeg."""
    binaries, datas = entries(project)
    assert [Path(source).stem for source, _ in binaries] == ["ffmpeg"]
    assert {Path(source).name for source, _ in datas} == {"COPYING.GPLv3", "NOTICE.txt"}
    assert {folder for _, folder in binaries + datas} == {INSTALLED_FFMPEG_FOLDER}


@pytest.mark.parametrize("missing", [LICENCE, Path(".venv-build/ffmpeg/NOTICE.txt")], ids=["licence", "notice"])
def test_a_missing_text_stops_the_build(entries, project, missing):
    """#835 A-6: FFmpeg is not handed out without its licence text and notice."""
    (project / missing).unlink()
    with pytest.raises(SystemExit, match="may not be shipped"):
        entries(project)


def test_a_missing_or_other_program_stops_the_build(entries, project):
    """#835 A-7: neither a program that is not of the pinned archive nor none at all is built in."""
    program, _ = entries(project)[0][0]
    Path(program).write_bytes(b"the program of an earlier pin")
    with pytest.raises(SystemExit, match="fetch_ffmpeg.py"):
        entries(project)
    Path(program).unlink()
    with pytest.raises(SystemExit, match="fetch_ffmpeg.py"):
        entries(project)


def test_manager_spec_uses_the_entries():
    """#835: the spec hands program and texts to PyInstaller, and keeps UPX off the program."""
    nodes = list(ast.walk(ast.parse(ALL_SPECS["manager"].read_text(encoding="utf-8"))))
    statements = {ast.unparse(node) for node in nodes if isinstance(node, (ast.Assign, ast.AugAssign))}
    keywords = {node.arg: ast.unparse(node.value) for node in nodes if isinstance(node, ast.keyword)}
    assert {"ffmpeg_binaries, ffmpeg_datas = ffmpeg_entries(PROJECT_ROOT)", "datas += ffmpeg_datas"} <= statements
    assert keywords["binaries"] == "ffmpeg_binaries"
    assert "ffmpeg_binaries" in keywords["upx_exclude"]


def test_the_licence_text_is_the_gpl_3():
    """#835 A-6: the committed text is the full GNU GPL version 3."""
    text = (REPO_ROOT / LICENCE).read_text(encoding="utf-8")
    assert text.lstrip().startswith("GNU GENERAL PUBLIC LICENSE\n                       Version 3, 29 June 2007")
    assert "END OF TERMS AND CONDITIONS" in text
