# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Is a series and platform of the Unreal plugin ready to assemble? (UP-PKG-1, UP-PKG-3)

Ready only if the shipped pin file has a pin for it, the pin's source digest is the digest of the shipped
source, the fetched build zip is a real file matching the pin's SHA-256 and passes the entry rules
(:mod:`shared.unreal_plugin_build.entries`). Standard library plus ``shared/``, no Django.
"""
import hashlib
import json
import logging
import os
import re
import stat
import threading
from pathlib import Path
from typing import NamedTuple, Optional

from shared.unreal.builds import SUPPORTED_SERIES
from shared.unreal_plugin_build import PLATFORMS, pins_file, plugin_source_dir, prebuilt_dir, prebuilt_zip
from shared.unreal_plugin_build.entries import BadBuild, check_build_zip
from shared.unreal_plugin_digest import source_digest

logger = logging.getLogger(__name__)

NOT_BUILT = "not_built"
SOURCE_MISMATCH = "source_mismatch"
BAD_BUILD = "bad_build"

_HEX64 = re.compile(r"[0-9a-f]{64}")
_PIN_KEYS = {"source_digest", "zip_sha256", "run_id"}


class Readiness(NamedTuple):
    ready: bool
    reason: Optional[str]
    build_zip: Optional[bytes]
    info: Optional[dict]


def series_names():
    """The supported series as ``"5.8"`` strings, sorted."""
    return [f"{major}.{minor}" for major, minor in sorted(SUPPORTED_SERIES)]


def _check_pin(where, pin):
    if not isinstance(pin, dict) or set(pin) != _PIN_KEYS:
        raise ValueError(f"{where}: a pin needs exactly {sorted(_PIN_KEYS)}")
    for key in ("source_digest", "zip_sha256"):
        if not isinstance(pin[key], str) or not _HEX64.fullmatch(pin[key]):
            raise ValueError(f"{where}: {key} must be 64 lowercase hex digits")
    run_id = pin["run_id"]
    if type(run_id) is not int or run_id <= 0:
        raise ValueError(f"{where}: run_id must be a positive integer")


def parse_pins(data) -> dict:
    """Check a decoded pins file and return its ``builds`` (``{series: {Platform: pin}}``); ``ValueError`` if bad."""
    if not isinstance(data, dict) or data.get("schema") != 1 or type(data.get("schema")) is not int:
        raise ValueError("the pins file schema must be 1")
    builds = data.get("builds")
    if set(data) != {"schema", "builds"} or not isinstance(builds, dict):
        raise ValueError("the pins file needs exactly schema and builds")
    platforms = {platform for _, platform, _ in PLATFORMS}
    for series, per_platform in builds.items():
        if series not in series_names() or not isinstance(per_platform, dict):
            raise ValueError(f"unsupported series {series!r}")
        for platform, pin in per_platform.items():
            if platform not in platforms:
                raise ValueError(f"unknown platform {platform!r}")
            _check_pin(f"{series} {platform}", pin)
    return builds


def read_pins(path=None) -> dict:
    """Read the pins file (default: the shipped one). Raises ``ValueError`` when it is malformed."""
    try:
        text = Path(pins_file() if path is None else path).read_text(encoding="utf-8")
        return parse_pins(json.loads(text))
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"the pins file cannot be read: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"the pins file is not valid JSON: {exc}") from exc


_digests = {}
_warned = set()
_state_lock = threading.Lock()


def reset():
    """Forget the shipped digest and the logged warnings (for tests)."""
    with _state_lock:
        _digests.clear()
        _warned.clear()


def shipped_digest() -> str:
    """The source digest of the shipped plugin source, computed once per process."""
    folder = plugin_source_dir()
    with _state_lock:
        if folder not in _digests:
            _digests[folder] = source_digest(folder)
        return _digests[folder]


def _warn_once(series, platform, reason, detail):
    with _state_lock:
        if (series, platform, reason) in _warned:
            return
        _warned.add((series, platform, reason))
    logger.warning("Unreal plugin %s %s is not ready (%s): %s", series, platform, reason, detail)


def _is_link(path) -> bool:
    st = os.lstat(path)
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


MAX_BUILD_ZIP = 32 * 1024 * 1024


def _links_on_path(zip_path: Path) -> bool:
    root = prebuilt_dir()
    parts = [zip_path] + [p for p in zip_path.parents if p == root or root in p.parents]
    return any(_is_link(p) for p in parts)


def _not_ready(series, platform, reason, detail):
    _warn_once(series, platform, reason, detail)
    return Readiness(False, reason, None, None)


def _verify(platform, pin, zip_path) -> Readiness:
    if _links_on_path(zip_path):
        raise BadBuild("the build zip or a folder above it is a link")
    if os.lstat(zip_path).st_size > MAX_BUILD_ZIP:
        raise BadBuild("the build zip is over 32 MiB")
    data = zip_path.read_bytes()
    if hashlib.sha256(data).hexdigest() != pin["zip_sha256"]:
        raise BadBuild("the build zip does not match its pin")
    info = check_build_zip(data, platform)
    if info["source_digest"] != pin["source_digest"]:
        raise BadBuild("the build's source digest is not the pin's")
    return Readiness(True, None, data, info)


def _pin(series, platform):
    """The pin of one series and platform, or ``None``; a malformed pins file is logged once as an ERROR."""
    try:
        return read_pins().get(series, {}).get(platform)
    except ValueError as exc:
        with _state_lock:
            first = "pins" not in _warned
            _warned.add("pins")
        if first:
            logger.error("The Unreal plugin pins file is malformed; no build is ready: %s", exc)
        return None


def check(series: str, platform: str) -> Readiness:
    """Check one series (``"5.8"``) and platform (``"Win64"``); the reasons are in the module's constants."""
    pin = _pin(series, platform)
    zip_path = prebuilt_zip(series, platform)
    if pin is None or not os.path.lexists(zip_path):
        return _not_ready(series, platform, NOT_BUILT, "no pin or no build zip")
    if pin["source_digest"] != shipped_digest():
        return _not_ready(series, platform, SOURCE_MISMATCH, "the pin is for another source")
    try:
        return _verify(platform, pin, zip_path)
    except (BadBuild, OSError) as exc:
        return _not_ready(series, platform, BAD_BUILD, str(exc))
