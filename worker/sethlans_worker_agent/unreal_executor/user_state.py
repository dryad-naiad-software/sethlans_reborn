# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Isolation of farm UE launches from the user's per-user Unreal files
(Unreal foundation FR-UE-27).

Mechanism on Windows (the folders, variables and texts of each system are in
``system_table``; on Linux the whole environment is made, ``launch_env``):
every UE child runs with ``USERPROFILE``, ``LOCALAPPDATA``,
``APPDATA``, ``HOMEDRIVE``/``HOMEPATH`` and ``TEMP``/``TMP`` pointed at one
persistent, owner-only **farm profile** ``P = CACHE_DIR\\ueprofile`` with its
folders pre-created (a missing folder makes ``SHGetKnownFolderPath`` fail
and UE fall back toward the drive root), plus ``-notraceserver``.

* ``isolation_env(P)`` / ``isolation_args()``: never taken from the worker's
  own environment. ``check_isolated_env`` is the runner's refusal (FR-UE-7).
  The variables and the check live in ``launch_env`` (re-exported here).
* ``ensure_profile(P)``: creates the profile's folders (and their parents)
  owner-only, refusing a link or a foreign owner anywhere on the way, and
  writes its files (Linux: ``user-dirs.dirs``) when they differ.
* ``check_known_folders(P)``: the known-folder probe
  (``known_folder_probe``) in the isolation environment; Local AppData,
  Roaming AppData, Documents and the temp path must **equal** the farm
  profile's (``GetLongPathNameW``, ``normcase``, no trailing separator).
  A failed call, a 10 s timeout, unparseable output or another path fails.
* The node condition built on it (a failed check disables Unreal until
  the next passing check) is ``isolation_state``.

The farm-profile config check lives in ``profile_config`` and the
housekeeping in ``profile_housekeeping`` (re-exported here). NF-6: nothing
here runs while Unreal is disabled; callers check ``config_unreal.ENABLED``.
"""
import json
import logging
import os
import stat
import subprocess  # nosec B404 - list-form, fixed arguments
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional, Sequence, Tuple

from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor import (
    known_folder_probe, launch_env, system_table, winpath, zen_private)
from sethlans_worker_agent.unreal_executor.launch_env import (  # noqa: F401 - re-exported
    IsolationError, check as check_isolated_env, isolation_env)
from sethlans_worker_agent.unreal_executor.profile_config import (  # noqa: F401 - re-exported
    ProfileConfigResult, scan_farm_profile_config)
from sethlans_worker_agent.unreal_executor.profile_housekeeping import housekeeping  # noqa: F401
from sethlans_worker_agent.unreal_executor.profile_leftovers import open_way
from sethlans_worker_agent.utils.helper_process import LeftRunning

logger = logging.getLogger(__name__)

PROFILE_DIRNAME = 'ueprofile'
NOTRACESERVER = '-notraceserver'
PROBE_ARG = '--sethlans-known-folder-probe'
PROBE_TIMEOUT_SECONDS = 10
PROBE_MAX_OUTPUT = 16 * 1024
SUMMARY = 'user_state=isolated'
_join = winpath.join


def profile_dir(cache_dir, slot: int = 0) -> str:
    """``CACHE_DIR\\ueprofile`` (slot 0) or ``CACHE_DIR\\ueprofile-s<n>`` (slot ``n``) as a string.

    Wrap it in ``Path`` for file work. Raises ``ValueError`` for a slot outside ``0..15``.
    """
    slot = zen_private.check_slot(slot)
    return _join(cache_dir, PROFILE_DIRNAME if slot == 0 else f"{PROFILE_DIRNAME}-s{slot}")


def isolation_args() -> Tuple[str, ...]:
    """Switches every farm UE launch carries for isolation (research §3.4)."""
    return (NOTRACESERVER,)


def profile_paths(profile) -> Tuple[Path, ...]:
    """``P`` and every folder of the farm profile, parents first."""
    paths = []
    for parts in system_table.current().profile_folders:
        for depth in range(len(parts) + 1):
            path = Path(profile).joinpath(*parts[:depth])
            if path not in paths:
                paths.append(path)
    return tuple(paths)


def ensure_profile(profile) -> int:
    """Create every farm-profile folder owner-only (or check it). Returns how many were created.

    The profile's files are written when they differ. Raises ``OSError`` on a link, a non-directory or a
    foreign owner.
    """
    created = sum(int(fs_safe.ensure_owned_dir(path)) for path in profile_paths(profile))
    for parts, text in system_table.current().profile_files:
        _ensure_file(Path(profile).joinpath(*parts), text)
    return created


def _ensure_file(path: Path, text: str) -> None:
    """Make ``path`` a file of our own with exactly ``text``; a link there is replaced, never followed."""
    wanted = text.encode('utf-8')
    try:
        st = fs_safe.lstat(path)
        if stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size == len(wanted) and path.read_bytes() == wanted:
            return
    except FileNotFoundError:
        pass
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name)  # 0600
    try:
        with os.fdopen(handle, 'wb') as stream:
            stream.write(wanted)
        os.replace(temporary, path)
    except OSError:
        fs_safe.remove_tree(temporary)
        raise


def _is_real_dir(path: Path) -> bool:
    try:
        st = fs_safe.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not fs_safe.is_reparse(st)


def missing_folders(profile) -> Tuple[str, ...]:
    """Farm-profile folders that are not real directories right now (a link counts as missing)."""
    record = system_table.current()
    return tuple(record.paths.sep.join(parts) for parts in record.profile_folders
                 if not all(_is_real_dir(Path(profile).joinpath(*parts[:depth]))
                            for depth in range(len(parts) + 1)))


def repair_profile(profile, trash_dir) -> int:
    """``ensure_profile`` after moving any link or non-directory on a profile path to ``trash_dir``.

    Review S4: a junction planted at, say, ``Profile\\AppData\\Roaming`` or
    ``Temp`` would persistently send farm launches into another folder (the
    artist's). It is treated like farm-profile config contamination: the
    link itself is renamed into ``CACHE_DIR\\trash\\`` (never followed, its
    target is untouched) and the folder is re-created owner-only, so the node
    stays usable. A real directory with a foreign owner cannot be repaired
    safely and raises ``OSError`` (the caller releases the job). Returns how
    many entries were moved aside.

    Where folders have mode bits, those the worker needs are opened for it
    first: a project may have closed one to everybody (#749).
    """
    record = system_table.current()
    if record.posix_rights:
        for parts in record.profile_folders + record.config_layers:
            open_way(profile, parts)
    moved = 0
    for path in profile_paths(profile):
        if not fs_safe.lexists(path) or _is_real_dir(path):
            continue
        if fs_safe.move_aside(path, trash_dir) is None:
            raise OSError(f"could not move {path} (a link or not a folder) to trash")
        moved += 1
    for parts, _text in record.profile_files:
        path = Path(profile).joinpath(*parts)
        if fs_safe.lexists(path) and _is_real_dir(path):  # a file or link there is replaced by ensure_profile
            if fs_safe.move_aside(path, trash_dir) is None:
                raise OSError(f"could not move the folder {path} to trash")
            moved += 1
    if moved:
        logger.warning("Farm profile: moved %d link(s) or non-folder(s) to trash and re-created the folders.", moved)
    ensure_profile(profile)
    return moved


def expected_known_folders(profile) -> Dict[str, str]:
    return {name: _join(profile, *parts) for name, parts, _label in system_table.current().known_folders}


@dataclass(frozen=True)
class KnownFolderResult:
    ok: bool
    reason: str = ''
    folder: str = ''
    path: str = ''
    checked_at: float = 0.0
    final: bool = False     # a program of the check could not be ended: no other check may start (UL-PROC-3)


def probe_command() -> list:
    """The probe child's argv: frozen worker + reserved argument, or ``python -I <file>``."""
    if getattr(sys, 'frozen', False):
        return [sys.executable, PROBE_ARG]
    return [sys.executable, '-I', os.path.abspath(known_folder_probe.__file__)]


def _failure(folder: str, path: str, clock: Callable[[], float]) -> KnownFolderResult:
    """``folder``: the probe's key; an empty one stands for the system's first known folder."""
    record = system_table.current()
    labels = {name: label for name, _parts, label in record.known_folders}
    label = labels.get(folder, folder) or record.known_folders[0][2]
    return KnownFolderResult(ok=False, folder=label, path=path,
                             reason=record.redirected_reason.format(folder=label, path=path), checked_at=clock())


def check_failure(why: str, clock: Callable[[], float]) -> KnownFolderResult:
    """The result of a check that could not say anything about a folder."""
    return _failure('', why, clock)


def evaluate_probe_output(stdout: str, profile, clock: Callable[[], float]) -> KnownFolderResult:
    """Compare the probe's JSON line with the farm profile."""
    try:
        data = json.loads(stdout.strip().splitlines()[-1])
        folders, errors = data['folders'], data.get('errors') or {}
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return check_failure('unparseable probe output', clock)
    if not isinstance(folders, dict) or not isinstance(errors, dict):
        return check_failure('unparseable probe output', clock)
    result = _compare(folders, errors, profile, clock)
    return replace(result, final=not result.ok and LeftRunning.__name__ in errors.values())


def _compare(folders: dict, errors: dict, profile, clock: Callable[[], float]) -> KnownFolderResult:
    for name, expected in expected_known_folders(profile).items():
        got = folders.get(name)
        if not isinstance(got, str) or not got:
            return _failure(name, f"an error ({str(errors.get(name, 'no value'))[:40]})", clock)
        if zen_private.normalize_path(got) != zen_private.normalize_path(expected):
            return _failure(name, got[:260], clock)
    return KnownFolderResult(ok=True, checked_at=clock())


def check_known_folders(profile, base_env: Optional[Mapping[str, str]] = None,
                        run: Callable = subprocess.run, clock: Callable[[], float] = None,
                        command: Optional[Sequence[str]] = None) -> KnownFolderResult:
    """Run the probe in the isolation environment and compare (FR-UE-27). Never raises."""
    clock = clock or time.monotonic
    env = launch_env.build(profile, base_env=base_env)
    argv = list(command) if command is not None else probe_command()
    try:
        completed = run(argv, env=env, cwd=str(profile), capture_output=True, text=True,
                        timeout=PROBE_TIMEOUT_SECONDS, creationflags=_no_window_flag())
    except subprocess.TimeoutExpired:
        return check_failure(f'a probe timeout ({PROBE_TIMEOUT_SECONDS} s)', clock)
    except (OSError, ValueError) as exc:
        return check_failure(f'a probe failure ({type(exc).__name__})', clock)
    return evaluate_probe_output((completed.stdout or '')[:PROBE_MAX_OUTPUT], profile, clock)


def _no_window_flag() -> int:
    return getattr(subprocess, 'CREATE_NO_WINDOW', 0) if sys.platform == 'win32' else 0
