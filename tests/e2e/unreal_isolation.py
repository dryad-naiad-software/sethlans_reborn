# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Isolation checks for the real Unreal E2E (Unreal foundation FR-T-8).

A farm render must leave the logged-in user's Unreal and Epic state alone.
``take_snapshot`` records, before the first launch and after the last:

- every file under the user's Unreal and Epic folders (relpath, size and
  ``st_mtime_ns``; this covers the artist's ``Common\\Zen\\Data``);
- an export of ``HKCU\\Software\\Epic Games`` minus the single value
  ``Zen\\HostAuth``, which every farm zenserver launch deletes (FR-UE-27);
- whether something listens on the artist's Zen port 8558;
- the size and ``st_mtime_ns`` of the archive on the share.

Away from Windows there is no registry; the folders are those of that system
(``unreal_e2e_system``), in the user's home and in the home the worker has.

Everything here only reads: the share, the registry and the user's
folders are never written. The registry export goes to a file in the
test's own temp dir.
"""

import os
import subprocess
from pathlib import Path

import psutil

from tests.e2e import unreal_e2e_system

ARTIST_ZEN_PORT = 8558
EPIC_REGISTRY_KEY = r"HKCU\Software\Epic Games"
_ZEN_SECTION = r"[HKEY_CURRENT_USER\Software\Epic Games\Zen]"
_HOSTAUTH_PREFIX = '"HostAuth"='
# Images that mean an Unreal editor (the artist's or a leftover) is running.
_EDITOR_PREFIXES = ("unrealeditor", "shadercompileworker")
_END_SECONDS = 30


def _walk(root):
    """``{relpath: (size, mtime_ns)}`` of every file under ``root``."""
    entries = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            full = os.path.join(dirpath, name)
            try:
                st = os.stat(full)
            except OSError:
                entries[os.path.relpath(full, root)] = ("unreadable",)
                continue
            entries[os.path.relpath(full, root)] = (st.st_size, st.st_mtime_ns)
    return entries


def _registry_lines(export_path):
    """The ``HKCU\\Software\\Epic Games`` export without ``Zen\\HostAuth``.

    Returns ``None`` when the key does not exist (``reg`` fails) and away from Windows.
    """
    if not unreal_e2e_system.is_windows():
        return None
    result = subprocess.run(
        ["reg", "export", EPIC_REGISTRY_KEY, str(export_path), "/y"],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode != 0:
        return None
    text = Path(export_path).read_bytes().decode("utf-16")
    lines, section = [], ""
    for line in text.splitlines():
        if line.startswith("["):
            section = line.strip()
        if section == _ZEN_SECTION and line.startswith(_HOSTAUTH_PREFIX):
            continue
        lines.append(line)
    return lines


def _is_listener(conn):
    # A bound socket without a peer. The dev machine's Windows build reports a
    # listener's TCP state wrongly (psutil: NONE), so the state is not used;
    # see ``unreal_network_watch``.
    return bool(conn.laddr) and not conn.raddr


def artist_zen_listening():
    """True when a process listens on the artist's Zen port."""
    try:
        connections = psutil.net_connections(kind="tcp")
    except psutil.Error:
        return False
    return any(_is_listener(c) and c.laddr.port == ARTIST_ZEN_PORT for c in connections)


def _stat_archive(archive):
    st = os.stat(archive)
    return st.st_size, st.st_mtime_ns


def take_snapshot(export_path, archive, worker_home=None):
    """Snapshot the user's Unreal/Epic state (and that in the worker's own ``HOME``), the registry and the archive."""
    return {
        "dirs": {
            label: _walk(path) if path.is_dir() else None
            for label, path in unreal_e2e_system.user_dirs(worker_home=worker_home).items()
        },
        "registry": _registry_lines(export_path),
        "zen_8558": artist_zen_listening(),
        "archive": _stat_archive(archive),
    }


def _dir_changes(before, after):
    problems = []
    for label, old in before.items():
        old, new = old or {}, after.get(label) or {}
        added = sorted(set(new) - set(old))
        removed = sorted(set(old) - set(new))
        changed = sorted(k for k in set(old) & set(new) if old[k] != new[k])
        for kind, paths in (("added", added), ("removed", removed), ("changed", changed)):
            if paths:
                problems.append(f"{label}: {len(paths)} {kind}, e.g. {paths[:5]}")
    return problems


def snapshot_differences(before, after):
    """Human-readable list of every isolation break between two snapshots."""
    problems = _dir_changes(before["dirs"], after["dirs"])
    if before["registry"] != after["registry"]:
        problems.append(
            f"{EPIC_REGISTRY_KEY} changed (outside the excluded Zen\\HostAuth value)"
        )
    if after["zen_8558"] and not before["zen_8558"]:
        problems.append(f"something now listens on the artist's Zen port {ARTIST_ZEN_PORT}")
    if before["archive"] != after["archive"]:
        problems.append(
            f"the share archive changed: {before['archive']} -> {after['archive']}"
        )
    return problems


def _programs():
    """``(folded image file name, process)`` of every running program."""
    for proc in psutil.process_iter():
        yield unreal_e2e_system.program_name(proc), proc


def running_unreal_processes():
    """``name (pid)`` of every Unreal editor or shader worker running now."""
    return [f"{name} ({proc.pid})" for name, proc in _programs() if name.startswith(_EDITOR_PREFIXES)]


def _command_and_folder(proc):
    text = []
    for read in (lambda: " ".join(proc.cmdline()), proc.cwd):
        try:
            text.append(read() or "")
        except (psutil.Error, OSError):  # ended meanwhile, or another user's
            continue
    return " ".join(text)


def orphans_of(cache_dir):
    """FR-T-8: farm programs, the editor, its shader workers, Zen, that name ``cache_dir`` after the jobs.

    A Zen server counts only away from Windows, where no Job Object ends it
    with the job (#753); it gets ``_END_SECONDS`` to notice that its editor is gone.
    """
    needle = os.path.normcase(str(cache_dir))
    images = unreal_e2e_system.farm_images() - {unreal_e2e_system.trace_image()}
    if unreal_e2e_system.is_windows():
        images -= {unreal_e2e_system.zen_image()}
    found = {
        proc: name for name, proc in _programs()
        if name in images and needle in os.path.normcase(_command_and_folder(proc))
    }
    if not unreal_e2e_system.is_windows():
        psutil.wait_procs(list(found), timeout=_END_SECONDS)
    return [f"{name} ({proc.pid})" for proc, name in found.items() if proc.is_running()]
