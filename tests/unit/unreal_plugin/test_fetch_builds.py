# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UP-PKG-2 (test 9): the fetch tool takes only the pinned run's artifact and refuses what does not check out."""
import json
import stat
import zipfile
import zlib

import pytest

from shared.unreal_plugin_build import readiness
from tests.unit.unreal_plugin import _fetch_fakes
from tests.unit.unreal_plugin._fetch_fakes import (DLL, LINUX_NAME, NAME, RUN_ID, artifact_zip, build_entries,
                                                   good, make_zip, pin_of, written)
from tools.unreal_plugin_fetch import cli

env = _fetch_fakes.env


def test_pinned_artifact_is_taken(env, caplog):
    """UP-PKG-2: the pinned run's artifact is downloaded, checked and written as it is."""
    build = good(env)
    assert cli.main([]) == 0
    assert written(env) == build
    assert not [r for r in caplog.records if "Win64" in r.getMessage() or "Windows" in r.getMessage()]
    assert {token for _, token in env.calls} == {"tok"}


@pytest.mark.parametrize("change", [
    {"event": "pull_request"}, {"path": ".github/workflows/other.yml"}, {"head_branch": "feature/x"},
    {"head_repository": {"full_name": "someone/fork"}}, {"conclusion": "failure"},
], ids=["pull_request", "other_workflow", "other_branch", "other_repo", "failed_run"])
def test_run_with_wrong_provenance_is_refused(env, caplog, change):
    """UP-PKG-2: a run from a pull request, another workflow, branch or repository, or a failed one, is ignored."""
    good(env)
    env.run.update(change)
    assert cli.main([]) == 0
    assert written(env) is None
    assert any(str(RUN_ID) in r.getMessage() and r.levelname == "WARNING" for r in caplog.records)


@pytest.mark.parametrize("how", ["other_run", "expired", "absent"])
def test_artifact_of_another_run_or_expired_is_ignored(env, how):
    """UP-PKG-2: a same-named artifact of another run, or an expired one, is never taken."""
    build = make_zip(build_entries())
    kw = {"other_run": {"run_id": 999}, "expired": {"expired": True}, "absent": {}}[how]
    if how != "absent":
        env.add(NAME, artifact_zip(NAME, build), **kw)
    env.pins["5.8"] = {"Win64": pin_of(build)}
    assert cli.main([]) == 0
    assert written(env) is None


def test_zip_not_matching_its_pin_is_refused(env, caplog):
    """UP-PKG-2: the zip's SHA-256 must equal the pin's."""
    good(env)
    env.pins["5.8"]["Win64"]["zip_sha256"] = "0" * 64
    cli.main([])
    assert written(env) is None
    assert any("pin" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("entries", [
    dict(extra=[("../x", b"x")]),
    dict(extra=[("/abs", b"x")]),
    dict(extra=[("Binaries/Win64/link.dll", b"Mod.dll", (stat.S_IFLNK | 0o777) << 16)]),
    dict(extra=[("Binaries/Win64/unlisted.dll", b"x")]),
    dict(drop=("Binaries/Win64/Mod.dll",)),
    dict(extra=[("Binaries/Win64/MOD.dll", DLL)]),
    dict(extra=[("Binaries/Win64/dir/", b"")]),
], ids=["dotdot", "absolute", "symlink", "unlisted", "missing_listed", "casefold_duplicate", "directory"])
def test_bad_entry_refuses_that_platform_only(env, entries):
    """UP-PKG-2: each bad entry refuses its platform; another platform of the same run is still taken."""
    bad = make_zip(build_entries(**entries))
    env.add(NAME, artifact_zip(NAME, bad))
    env.pins["5.8"] = {"Win64": pin_of(bad)}
    other = good(env, "Linux", LINUX_NAME)
    assert cli.main([]) == 0
    assert written(env, "Win64") is None
    assert written(env, "Linux") == other


@pytest.mark.parametrize("wrapped", [
    [("other.zip", b"x")], [(f"{NAME}.zip", b"x"), ("extra.txt", b"y")],
    [(f"{NAME}.zip", b"x", (stat.S_IFLNK | 0o777) << 16)],
], ids=["wrong_name", "two_members", "link"])
def test_artifact_zip_must_hold_exactly_the_build_zip(env, wrapped):
    """UP-PKG-2: the artifact zip holds exactly one plain member named for the artifact."""
    build = make_zip(build_entries())
    env.add(NAME, make_zip(wrapped))
    env.pins["5.8"] = {"Win64": pin_of(build)}
    cli.main([])
    assert written(env) is None


@pytest.mark.parametrize("what", ["commit", "digest"])
def test_build_of_another_commit_or_digest_is_refused(env, what):
    """UP-PKG-2: the build's own git_commit must be the run's head_sha and its digest the pin's."""
    good(env, **({"commit": "d" * 40} if what == "commit" else {"digest": "b" * 64}))
    cli.main([])
    assert written(env) is None


def test_missing_platform_is_a_warning_and_summary_line(env, caplog, tmp_path, monkeypatch):
    """UP-PKG-2: a platform with no pin is a WARNING and a workflow summary line; nothing fails."""
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    good(env)
    assert cli.main([]) == 0
    assert "Unreal plugin, macOS: not built for this source" in summary.read_text(encoding="utf-8")
    assert any("macOS" in r.getMessage() and r.levelname == "WARNING" for r in caplog.records)


def test_pin_for_other_source_is_skipped_without_network(env, caplog):
    """UP-PKG-2: a pin whose digest differs from the checked-out source is skipped before any request."""
    build = make_zip(build_entries())
    env.pins["5.8"] = {"Win64": pin_of(build, digest="b" * 64)}
    assert cli.main([]) == 0
    assert env.calls == []
    assert any("Windows" in r.getMessage() for r in caplog.records)


def test_files_not_written_in_this_run_are_removed(env):
    """UP-PKG-2: at start every file under prebuilt/ is removed, then the run's own are written."""
    stale = env.prebuilt / "ue5.7" / "Win64.zip"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"old")
    good(env)
    cli.main([])
    assert not stale.exists()
    assert written(env) is not None
    assert not list(env.prebuilt.rglob("*.part"))


def test_no_token_fetches_nothing(env, monkeypatch, caplog):
    """UP-PKG-2: no token is a WARNING, nothing is fetched, exit 0."""
    monkeypatch.delenv("GITHUB_TOKEN")
    good(env)
    assert cli.main([]) == 0
    assert env.calls == []
    assert any("no GITHUB_TOKEN" in r.getMessage() for r in caplog.records)


def test_gh_token_is_the_fallback(env, monkeypatch):
    """UP-PKG-2: the token comes from GITHUB_TOKEN, else GH_TOKEN."""
    monkeypatch.delenv("GITHUB_TOKEN")
    monkeypatch.setenv("GH_TOKEN", "other")
    good(env)
    cli.main([])
    assert {token for _, token in env.calls} == {"other"}


def test_malformed_pins_file_exits_2(tmp_path, monkeypatch):
    """UP-PKG-2: a malformed pins file is exit 2 (the tool does not guess)."""
    pins = tmp_path / "pins.json"
    pins.write_text('{"schema": 2, "builds": {}}', encoding="utf-8")
    monkeypatch.setattr(cli, "read_pins", lambda: readiness.read_pins(pins))
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    assert cli.main([]) == 2


def test_wrong_arguments_exit_2():
    """UP-PKG-2: wrong arguments are exit 2."""
    with pytest.raises(SystemExit) as exc:
        cli.main(["--pin", "abc"])
    assert exc.value.code == 2


def test_pin_mode_prints_entries_and_leaves_out_a_refused_artifact(env, capsys):
    """UP-PKG-1/2: --pin checks the run, prints pin entries as JSON, and leaves out a refused artifact."""
    build = good(env)
    bad = make_zip(build_entries("Linux", extra=[("../x", b"x")]))
    env.add(LINUX_NAME, artifact_zip(LINUX_NAME, bad))
    env.add("unrelated-artifact", b"not a zip")
    assert cli.main(["--pin", str(RUN_ID)]) == 0
    assert json.loads(capsys.readouterr().out) == {"5.8": {"Win64": pin_of(build)}}


def test_pin_mode_refuses_a_run_with_wrong_provenance(env):
    """UP-PKG-2: --pin applies the same provenance checks to the run."""
    good(env)
    env.run["event"] = "push"
    assert cli.main(["--pin", str(RUN_ID)]) == 2


@pytest.mark.parametrize("status, taken", [("ahead", True), ("identical", True), ("behind", False), ("diverged", False)])
def test_run_commit_must_be_on_master(env, status, taken):
    """UP-PKG-2: a run on a tag named master is refused: master must contain the run's head_sha."""
    good(env)
    env.compare = {"status": status}
    cli.main([])
    assert (written(env) is not None) is taken
    assert cli.main(["--pin", str(RUN_ID)]) == (0 if taken else 2)


def test_failed_master_compare_refuses_the_run(env):
    """UP-PKG-2: a compare request that fails refuses the run."""
    good(env)
    env.compare = None
    cli.main([])
    assert written(env) is None


@pytest.mark.parametrize("branch", [None, {}, {"commit": {}}, {"commit": {"sha": "master"}}, {"commit": {"sha": "E" * 40}}],
                         ids=["request_fails", "no_commit", "no_sha", "not_hex", "uppercase"])
def test_bad_master_branch_answer_refuses_the_run(env, branch):
    """UP-PKG-2: master's SHA must be read (40 lowercase hex) before the compare; else the run is refused."""
    good(env)
    env.branch = branch
    cli.main([])
    assert written(env) is None
    assert cli.main(["--pin", str(RUN_ID)]) == 2


@pytest.mark.parametrize("error", [zipfile.BadZipFile("x"), RuntimeError("x"), NotImplementedError("x"),
                                   zlib.error("x"), EOFError("x"), OSError("x")],
                         ids=lambda e: type(e).__name__)
def test_unexpected_read_error_refuses_that_platform_only(env, monkeypatch, error):
    """UP-PKG-2: an unexpected error while reading an artifact refuses that platform with a warning, never a crash."""
    good(env)
    other = good(env, "Linux", LINUX_NAME)
    real_open = zipfile.ZipFile.open

    def opener(self, name, *args, **kw):
        if getattr(name, "filename", name) == f"{NAME}.zip":
            raise error
        return real_open(self, name, *args, **kw)

    monkeypatch.setattr(zipfile.ZipFile, "open", opener)
    assert cli.main([]) == 0
    assert written(env, "Win64") is None
    assert written(env, "Linux") == other
