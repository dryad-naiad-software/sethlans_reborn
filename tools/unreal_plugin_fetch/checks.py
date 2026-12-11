# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The fetch tool's checks (UP-PKG-2): run provenance, which artifact, the artifact zip, the build zip.

Every refusal is a :class:`Refused` with a short reason; the caller turns it into one WARNING for that platform.
"""
import hashlib
import io
import re
import stat
import zipfile
import zlib

from shared.unreal_plugin_build.entries import BadBuild, check_build_zip
from tools.unreal_plugin_fetch import rest

WORKFLOW_PATH = ".github/workflows/unreal-plugin-build.yml"
ARTIFACT_LIMIT = 64 * 1024 * 1024
BUILD_ZIP_LIMIT = 32 * 1024 * 1024
SHA40 = re.compile(r"[0-9a-f]{40}")


class Refused(Exception):
    """A run, artifact or build zip that fails a check."""


def check_run(repo: str, run_id: int, token: str) -> dict:
    """Fetch the run and check its provenance; return it."""
    try:
        run = rest.get_json(f"{rest.API}/repos/{repo}/actions/runs/{run_id}", token)
    except rest.FetchError as exc:
        raise Refused(f"the run cannot be read ({exc})") from exc
    if not isinstance(run, dict):
        raise Refused("the run answer is not an object")
    head_repo = run.get("head_repository")
    head_repo = head_repo.get("full_name") if isinstance(head_repo, dict) else None
    expected = {"path": WORKFLOW_PATH, "event": "workflow_dispatch", "head_branch": "master", "conclusion": "success"}
    for key, want in expected.items():
        if run.get(key) != want:
            raise Refused(f"the run's {key} is {run.get(key)!r}, not {want!r}")
    if head_repo != repo:
        raise Refused(f"the run comes from repository {head_repo!r}, not {repo!r}")
    if not isinstance(run.get("head_sha"), str) or not run["head_sha"]:
        raise Refused("the run has no head_sha")
    check_on_master(repo, run["head_sha"], token)
    return run


def check_on_master(repo: str, head_sha: str, token: str) -> None:
    """The run's commit must be on master (a tag named master is not): master is ahead of it or identical.

    Master's own SHA is read first, so the comparison is against that commit and never against a ref name.
    """
    try:
        branch = rest.get_json(f"{rest.API}/repos/{repo}/branches/master", token)
        commit = branch.get("commit") if isinstance(branch, dict) else None
        master_sha = commit.get("sha") if isinstance(commit, dict) else None
        if not isinstance(master_sha, str) or not SHA40.fullmatch(master_sha):
            raise Refused("master's commit SHA cannot be read")
        body = rest.get_json(f"{rest.API}/repos/{repo}/compare/{head_sha}...{master_sha}?per_page=1", token)
    except rest.FetchError as exc:
        raise Refused(f"the commit cannot be compared with master ({exc})") from exc
    status = body.get("status") if isinstance(body, dict) else None
    if status not in ("ahead", "identical"):
        raise Refused(f"the run's commit is not on master (compare status {status!r})")


def list_artifacts(repo: str, run_id: int, token: str) -> list:
    """The run's artifacts that belong to it and are not expired."""
    try:
        body = rest.get_json(f"{rest.API}/repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100", token)
    except rest.FetchError as exc:
        raise Refused(f"the artifact list cannot be read ({exc})") from exc
    listed = body.get("artifacts") if isinstance(body, dict) else None
    if not isinstance(listed, list):
        raise Refused("the artifact list answer is not a list")
    return [a for a in listed if isinstance(a, dict) and isinstance(a.get("name"), str)
            and type(a.get("id")) is int and not a.get("expired")
            and isinstance(a.get("workflow_run"), dict) and a["workflow_run"].get("id") == run_id]


def unwrap(artifact_zip: bytes, name: str) -> bytes:
    """The one member ``<name>.zip`` of a downloaded artifact zip (no other member, no link, at most 32 MiB)."""
    try:
        with zipfile.ZipFile(io.BytesIO(artifact_zip)) as zf:
            infos = zf.infolist()
            if len(infos) != 1 or infos[0].filename != f"{name}.zip":
                raise Refused(f"the artifact must hold exactly one member, {name}.zip")
            zi = infos[0]
            if stat.S_IFMT(zi.external_attr >> 16) not in (0, stat.S_IFREG):
                raise Refused("the artifact member is a link or special file")
            if zi.file_size > BUILD_ZIP_LIMIT:
                raise Refused("the artifact member is too large")
            with zf.open(zi) as handle:
                data = handle.read(BUILD_ZIP_LIMIT + 1)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error, EOFError, OSError) as exc:
        raise Refused(f"the artifact cannot be read as a zip ({exc})") from exc
    if len(data) > BUILD_ZIP_LIMIT:
        raise Refused("the artifact member is too large")
    return data


def download_build_zip(repo: str, artifact: dict, token: str) -> bytes:
    """Download an artifact and unwrap its build zip (not yet checked against a pin)."""
    try:
        data = rest.http_get(f"{rest.API}/repos/{repo}/actions/artifacts/{artifact['id']}/zip", token, ARTIFACT_LIMIT)
    except rest.FetchError as exc:
        raise Refused(f"the artifact cannot be downloaded ({exc})") from exc
    return unwrap(data, artifact["name"])


def check_build(data: bytes, platform: str, run: dict, source_digest=None, zip_sha256=None) -> dict:
    """Check a build zip: the pin's hash and digest when given, the entry rules, and the build's own commit."""
    if zip_sha256 is not None and hashlib.sha256(data).hexdigest() != zip_sha256:
        raise Refused("the zip does not match its pin")
    try:
        info = check_build_zip(data, platform)
    except BadBuild as exc:
        raise Refused(f"the build zip is refused ({exc})") from exc
    if info["git_commit"] != run["head_sha"]:
        raise Refused("the build's commit is not the run's head_sha")
    if source_digest is not None and info["source_digest"] != source_digest:
        raise Refused("the build's source digest is not the pin's")
    return info
