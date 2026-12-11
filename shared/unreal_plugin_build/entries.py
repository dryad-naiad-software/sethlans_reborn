# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The entry rules of a prebuilt build zip (UP-PKG-2, UP-PKG-3); one copy, used by the readiness check and the fetch tool.

Standard library plus ``shared/``; the zip is never extracted.
"""
import hashlib
import io
import json
import re
import stat
import zipfile
import zlib

from shared.unreal.share_paths import validate_share_relpath

MAX_ENTRIES = 256
MAX_TOTAL = 128 * 1024 * 1024
MAX_INFO = 1024 * 1024
UPLUGIN = "SethlansUnreal.uplugin"
INFO_NAME = "build-info.json"
HEX64 = re.compile(r"[0-9a-f]{64}")


class BadBuild(ValueError):
    """A build zip that breaks the entry rules."""


def _relpath(name) -> str:
    try:
        return validate_share_relpath(name, kind="file")
    except ValueError as exc:
        raise BadBuild(f"bad entry name {name!r}: {exc}") from exc


def _check_names(infos, platform):
    prefix = f"Binaries/{platform}/"
    seen = set()
    for zi in infos:
        name = zi.filename
        if _relpath(name) != name:
            raise BadBuild(f"entry name {name!r} is not in its normal form")
        mode = zi.external_attr >> 16
        if stat.S_IFMT(mode) not in (0, stat.S_IFREG):
            raise BadBuild(f"entry {name!r} is a link or special file")
        if name.casefold() in seen:
            raise BadBuild(f"duplicate entry {name!r}")
        seen.add(name.casefold())
        if name not in (UPLUGIN, INFO_NAME) and not name.startswith(prefix):
            raise BadBuild(f"entry {name!r} is not allowed")


def _read(zf, zi, limit, budget):
    """Read an entry up to ``limit`` bytes, enforcing the size while reading; ``budget`` is a one-item total."""
    with zf.open(zi) as handle:
        data = handle.read(limit + 1)
    budget[0] += len(data)
    if len(data) > limit or budget[0] > MAX_TOTAL:
        raise BadBuild(f"entry {zi.filename!r} is too large")
    return data


def _check_info(info, platform) -> dict:
    if not isinstance(info, dict):
        raise BadBuild("build-info.json is not an object")
    expected = {"schema": 1, "plugin": "SethlansUnreal", "platform": platform}
    for key, value in expected.items():
        if info.get(key) != value or type(info.get(key)) is not type(value):
            raise BadBuild(f"build-info.json {key} must be {value!r}")
    for key in ("source_digest", "git_commit"):
        if not isinstance(info.get(key), str):
            raise BadBuild(f"build-info.json {key} must be a string")
    files = info.get("files")
    if not isinstance(files, dict):
        raise BadBuild("build-info.json files must be an object")
    prefix = f"Binaries/{platform}/"
    for key, digest in files.items():
        _relpath(key)
        if not key.startswith(prefix):
            raise BadBuild(f"files key {key!r} is outside {prefix}")
        if not isinstance(digest, str) or not HEX64.fullmatch(digest):
            raise BadBuild(f"files hash of {key!r} is not 64 lowercase hex digits")
    return info


def _json_member(zf, zi, limit, budget, what):
    try:
        return json.loads(_read(zf, zi, limit, budget))
    except (ValueError, UnicodeDecodeError) as exc:
        raise BadBuild(f"{what} is not valid JSON: {exc}") from exc


def _check_members(zf, by_name, platform):
    budget = [0]
    info = _check_info(_json_member(zf, by_name[INFO_NAME], MAX_INFO, budget, INFO_NAME), platform)
    if {n for n in by_name if n.startswith("Binaries/")} != set(info["files"]):
        raise BadBuild("the Binaries entries and the build-info files differ")
    for name, digest in info["files"].items():
        if hashlib.sha256(_read(zf, by_name[name], MAX_TOTAL, budget)).hexdigest() != digest:
            raise BadBuild(f"entry {name!r} does not match its listed hash")
    if not isinstance(_json_member(zf, by_name[UPLUGIN], MAX_INFO, budget, UPLUGIN), dict):
        raise BadBuild(f"{UPLUGIN} is not an object")
    return info


READ_ERRORS = (zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error, EOFError, ValueError,
               RecursionError, OSError)


def check_build_zip(data: bytes, platform: str) -> dict:
    """Check a build zip's bytes; return the parsed ``build-info.json`` or raise :class:`BadBuild`.

    Any error from reading the zip is a :class:`BadBuild`, so callers see no other exception.
    """
    try:
        return _check_zip(data, platform)
    except BadBuild:
        raise
    except READ_ERRORS as exc:
        raise BadBuild(f"the zip cannot be read: {type(exc).__name__}: {exc}") from exc


def _check_zip(data: bytes, platform: str) -> dict:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise BadBuild(f"not a zip: {exc}") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise BadBuild(f"more than {MAX_ENTRIES} entries")
        if sum(zi.file_size for zi in infos) > MAX_TOTAL:
            raise BadBuild("the entries are too large")
        _check_names(infos, platform)
        by_name = {zi.filename: zi for zi in infos}
        if INFO_NAME not in by_name or UPLUGIN not in by_name:
            raise BadBuild(f"{INFO_NAME} and {UPLUGIN} are both needed")
        return _check_members(zf, by_name, platform)
