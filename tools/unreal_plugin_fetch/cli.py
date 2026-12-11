# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The fetch tool's modes (UP-PKG-2): fetch every pinned build, or print pin entries for one run (``--pin``)."""
import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import sys

from shared.unreal_plugin_build import PLATFORMS, prebuilt_dir, prebuilt_zip
from shared.unreal_plugin_build.readiness import read_pins, series_names, shipped_digest
from tools.unreal_plugin_fetch import checks, rest
from tools.unreal_plugin_fetch.checks import Refused

DEFAULT_REPO = "dryad-naiad-software/sethlans_reborn"
ARTIFACT_RE = re.compile(r"unreal-plugin-ue(\d+\.\d+)-(Win64|Linux|Mac)-([0-9a-f]{16})")
DISPLAY = {platform: display for _, platform, display in PLATFORMS}
log = logging.getLogger("fetch_unreal_plugin_builds")


def say(series, platform, run_id, reason):
    """One WARNING line, also appended to the workflow summary when there is one."""
    where = f"Unreal plugin {series}, {DISPLAY[platform]}" + (f", run {run_id}" if run_id else "")
    log.warning("%s: %s", where, reason)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        try:
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(f"Unreal plugin, {DISPLAY[platform]}: {reason}\n")
        except OSError as exc:
            log.warning("the workflow summary cannot be written: %s", exc)


def write_zip(series, platform, data):
    target = prebuilt_zip(series, platform)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    part.write_bytes(data)
    os.replace(part, target)


def clear_prebuilt():
    """Remove every file under ``prebuilt/`` (none was written yet in this run)."""
    folder = prebuilt_dir()
    if folder.is_symlink() or folder.is_file():
        folder.unlink()
    elif folder.exists():
        shutil.rmtree(folder)


def _find(artifacts, name):
    found = [a for a in artifacts if a["name"] == name]
    if len(found) != 1:
        raise Refused(f"{len(found)} artifacts are named {name}, not one")
    return found[0]


def fetch_one(repo, token, series, platform, pin, runs, digest):
    """Check and write one pinned build; ``Refused`` says why it was not taken."""
    run_id = pin["run_id"]
    if run_id not in runs:
        run = checks.check_run(repo, run_id, token)
        runs[run_id] = (run, checks.list_artifacts(repo, run_id, token))
    run, artifacts = runs[run_id]
    artifact = _find(artifacts, f"unreal-plugin-ue{series}-{platform}-{digest[:16]}")
    data = checks.download_build_zip(repo, artifact, token)
    checks.check_build(data, platform, run, source_digest=pin["source_digest"], zip_sha256=pin["zip_sha256"])
    write_zip(series, platform, data)


def fetch_all(repo, token, pins) -> None:
    digest = shipped_digest()
    runs = {}
    for series in series_names():
        for _, platform, _ in PLATFORMS:
            pin = pins.get(series, {}).get(platform)
            if pin is None:
                say(series, platform, None, "not built for this source (no pin)")
            elif pin["source_digest"] != digest:
                say(series, platform, pin["run_id"], "not built for this source (the pin is for other source)")
            else:
                try:
                    fetch_one(repo, token, series, platform, pin, runs, digest)
                except (Refused, rest.FetchError) as exc:
                    say(series, platform, pin["run_id"], f"refused: {exc}")


def pin_run(repo, token, run_id) -> dict:
    """The pin entries of one run's ``unreal-plugin-ue*`` artifacts, after the same checks (no pin to compare)."""
    run = checks.check_run(repo, run_id, token)
    result = {}
    for artifact in checks.list_artifacts(repo, run_id, token):
        if not artifact["name"].startswith("unreal-plugin-ue"):
            continue
        match = ARTIFACT_RE.fullmatch(artifact["name"])
        try:
            if match is None or match.group(1) not in series_names():
                raise Refused("the artifact name is not unreal-plugin-ue<series>-<Platform>-<digest16>")
            series, platform, digest16 = match.groups()
            if platform in result.get(series, {}):
                raise Refused("a second artifact for the same series and platform")
            data = checks.download_build_zip(repo, artifact, token)
            info = checks.check_build(data, platform, run)
            if not info["source_digest"].startswith(digest16):
                raise Refused("the build's source digest does not match the artifact name")
            result.setdefault(series, {})[platform] = {
                "source_digest": info["source_digest"], "zip_sha256": hashlib.sha256(data).hexdigest(), "run_id": run_id}
        except (Refused, rest.FetchError) as exc:
            log.warning("Unreal plugin artifact %s, run %s: refused: %s", artifact["name"], run_id, exc)
    return result


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Fetch the pinned Unreal plugin builds, or print pins for a run.")
    parser.add_argument("--pin", type=int, metavar="RUN_ID", help="print pin entries for this run's artifacts")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPO)
    args = parser.parse_args(argv)
    if args.pin is not None and args.pin <= 0:
        parser.error("--pin needs a positive run id")
    return args


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    args = parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if args.pin is not None:
        if not token:
            log.error("--pin needs GITHUB_TOKEN or GH_TOKEN")
            return 2
        try:
            result = pin_run(args.repo, token, args.pin)
        except (Refused, rest.FetchError) as exc:
            log.error("Unreal plugin run %s: refused: %s", args.pin, exc)
            return 2
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    try:
        pins = read_pins()
    except ValueError as exc:
        log.error("Unreal plugin pins file: %s", exc)
        return 2
    clear_prebuilt()
    if not token:
        log.warning("Unreal plugin: no GITHUB_TOKEN or GH_TOKEN; no build zips fetched")
        return 0
    fetch_all(args.repo, token, pins)
    return 0
