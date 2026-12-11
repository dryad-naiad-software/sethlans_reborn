# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fakes for the fetch tool's tests (UP-PKG-2): zip builders, a fake GitHub REST ``Net`` and the ``env`` fixture.

The REST answers are faked by patching the tool's one HTTP function; nothing here touches the network.
"""
import hashlib
import io
import json
import zipfile

import pytest

from tools.unreal_plugin_fetch import cli, rest

REPO = "dryad-naiad-software/sethlans_reborn"
DIGEST = "a" * 64
COMMIT = "c" * 40
NAME = f"unreal-plugin-ue5.8-Win64-{DIGEST[:16]}"
LINUX_NAME = f"unreal-plugin-ue5.8-Linux-{DIGEST[:16]}"
DLL = b"dll-bytes"
RUN_ID = 777
MASTER_SHA = "e" * 40


def make_zip(entries):
    """``entries``: ``(name, bytes)`` or ``(name, bytes, external_attr)`` tuples, written in order."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for entry in entries:
            zi = zipfile.ZipInfo(entry[0])
            zi.external_attr = entry[2] if len(entry) > 2 else 0
            zf.writestr(zi, entry[1])
    return buf.getvalue()


def build_entries(platform="Win64", commit=COMMIT, digest=DIGEST, extra=(), drop=()):
    files = {f"Binaries/{platform}/Mod.dll": hashlib.sha256(DLL).hexdigest()}
    info = {"schema": 1, "plugin": "SethlansUnreal", "platform": platform, "source_digest": digest,
            "git_commit": commit, "files": files}
    entries = [("SethlansUnreal.uplugin", b"{}"), ("build-info.json", json.dumps(info).encode()),
               (f"Binaries/{platform}/Mod.dll", DLL)]
    return [e for e in entries if e[0] not in drop] + list(extra)


def artifact_zip(name, build):
    return make_zip([(f"{name}.zip", build)])


class Net:
    """Fake REST: routes by URL; records every call as ``(url, token)``."""

    def __init__(self):
        self.run = {"path": ".github/workflows/unreal-plugin-build.yml", "event": "workflow_dispatch",
                    "head_branch": "master", "head_repository": {"full_name": REPO}, "conclusion": "success",
                    "head_sha": COMMIT}
        self.branch = {"commit": {"sha": MASTER_SHA}}
        self.compare = {"status": "ahead"}
        self.artifacts = []
        self.zips = {}
        self.calls = []

    def add(self, name, artifact_zip_bytes, art_id=None, run_id=RUN_ID, expired=False):
        art_id = art_id or len(self.artifacts) + 10
        self.artifacts.append({"id": art_id, "name": name, "expired": expired, "workflow_run": {"id": run_id}})
        self.zips[art_id] = artifact_zip_bytes

    def __call__(self, url, token, limit):
        self.calls.append((url, token))
        base = f"{rest.API}/repos/{REPO}/actions/"
        if url == f"{rest.API}/repos/{REPO}/branches/master":
            if self.branch is None:
                raise rest.FetchError(f"{url} answered 404")
            return json.dumps(self.branch).encode()
        if url == f"{rest.API}/repos/{REPO}/compare/{COMMIT}...{MASTER_SHA}?per_page=1":
            if self.compare is None:
                raise rest.FetchError(f"{url} answered 404")
            return json.dumps(self.compare).encode()
        if url == f"{base}runs/{RUN_ID}":
            return json.dumps(self.run).encode()
        if url.startswith(f"{base}runs/{RUN_ID}/artifacts"):
            return json.dumps({"artifacts": self.artifacts}).encode()
        for art_id, data in self.zips.items():
            if url == f"{base}artifacts/{art_id}/zip":
                return data
        raise rest.FetchError(f"{url} answered 404")


def pin_of(build, run_id=RUN_ID, digest=DIGEST):
    return {"source_digest": digest, "zip_sha256": hashlib.sha256(build).hexdigest(), "run_id": run_id}


@pytest.fixture
def env(tmp_path, monkeypatch):
    net = Net()
    prebuilt = tmp_path / "prebuilt"
    pins = {}
    monkeypatch.setattr(rest, "http_get", net)
    monkeypatch.setattr(cli, "prebuilt_dir", lambda: prebuilt)
    monkeypatch.setattr(cli, "prebuilt_zip", lambda series, platform: prebuilt / f"ue{series}" / f"{platform}.zip")
    monkeypatch.setattr(cli, "shipped_digest", lambda: DIGEST)
    monkeypatch.setattr(cli, "read_pins", lambda: pins)
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    net.pins, net.prebuilt = pins, prebuilt
    return net


def good(env, platform="Win64", name=NAME, **kw):
    """Add a good build as the pinned run's artifact and pin it."""
    build = make_zip(build_entries(platform, **kw))
    env.add(name, artifact_zip(name, build))
    env.pins.setdefault("5.8", {})[platform] = pin_of(build)
    return build


def written(env, platform="Win64"):
    path = env.prebuilt / "ue5.8" / f"{platform}.zip"
    return path.read_bytes() if path.is_file() else None
