# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``sethlans --remove-data [--remove-data-result <file>]``: remove this account's Sethlans data
(FR-IN-5).

Used by the uninstallers. :func:`run`:

1. creates the result file first, when asked (``launcher.result_file``);
2. refuses the Windows SYSTEM account (``launcher.account_check``);
3. finds the settings folder of the account running it
   (``shared.settings_file.get_settings_dir``) and never looks for any
   other account's folders; no folder means nothing to remove;
4. refuses, before anything is read or locked, a settings folder that is
   a link or junction (nothing under it, and no data folder its
   ``sethlans.ini`` names, is touched) or that shows no sign of being
   Sethlans's (so no lock file is left in someone else's folder);
5. takes the launcher's single-instance lock of that folder, so nothing
   is removed while Sethlans runs (refused, exit 2). What a crashed
   launcher left running is then waited for and ended
   (``launcher.leftovers``, #610); while anything of it still runs,
   nothing is removed (exit 2);
6. under the lock, reads ``[paths] data_dir`` from ``sethlans.ini``
   (``shared.settings_file.settings_path``; a file that cannot be read,
   or a relative value, removes nothing, so a later run still finds the
   data folder; no value: the data is in the settings folder), and
   passes both folders as absolute paths to
   ``shared.data_removal.remove_data``, which removes only Sethlans's own
   names and keeps the rest. The lock file is kept out of that;
7. removes the lock file last: on POSIX while the lock is still held,
   then lets the lock go; on Windows (an open file cannot be deleted)
   just after letting it go. Then the emptied settings folder;
8. prints what was removed and, after it and marked, what was left and
   why, and writes the same to the result file:
   ``{"ok", "removed": [path, ...], "left": [[path, why], ...], "errors"}``.

The account's login entry (Start at login: the Windows ``Run`` value, the macOS LaunchAgent or the
Linux autostart file, FR-AL-7) is removed too, under the skip conditions of ``launcher.login_start``,
and listed with the rest: also when there is no settings folder or it is refused (a link, no sign of
Sethlans, not a folder, an error), never while Sethlans runs.

Exit 0 when nothing failed (files that are not Sethlans's, and folders
they keep, may stay), 1 when something stayed because it could not be
removed or was refused, 2 when the whole run was refused (SYSTEM,
Sethlans running, the result file, a settings path that cannot be used).
Nothing is written to ``logs/`` (it is being removed).
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import List, Optional, Tuple

from launcher import child_env, leftovers, login_start
from launcher.account_check import system_refusal
from launcher.login_start import result as login_result
from launcher.result_file import ResultFile
from launcher.single_instance import acquire_single_instance_lock, release_lock
from shared import data_removal, settings_file
from shared.data_folder_rules import is_link
from shared.data_removal_names import has_settings_sign
from shared.launcher_names import LAUNCHER_LOCK_NAME

EXIT_DONE = 0
EXIT_LEFT = 1
EXIT_REFUSED = 2

RUNNING = "Sethlans is running for this account. Stop it first. Nothing was removed."
LINKED = "a link or junction, so nothing was removed (not even the data folder its settings name)"
NO_SIGN = "has no Sethlans settings file, marker or setup state, so nothing in it was removed"
UNFORESEEN = "Data removal stopped on an unexpected error."
# The reasons ``remove_data`` gives for what it keeps on purpose; any other reason is a failure or a refusal.
NOT_FAILURES = frozenset({data_removal.FOREIGN, data_removal.HOLDS_ROOT, data_removal.MARKER_KEPT, data_removal.KEPT})
WINDOWS = os.name == "nt"
# This command sets up no logging, so Python would print the warnings of ``leftovers``, which name PIDs, to the
# terminal. What a person needs to know is printed here.
logging.getLogger(leftovers.__name__).addHandler(logging.NullHandler())


def _key(path) -> str:
    return os.path.normcase(os.path.normpath(os.fspath(path)))


def data_root(ini: Path) -> Tuple[Optional[Path], Optional[str]]:
    """``([paths] data_dir as an absolute path or None, why nothing may be removed or None)``."""
    try:
        parser = settings_file.read_settings(ini)
    except settings_file.SettingsFileError as exc:
        return None, f"{exc}; the data folder it names is unknown, so nothing was removed"
    raw = parser.get(settings_file.SECTION_PATHS, settings_file.KEY_DATA_DIR, fallback="").strip()
    if not raw:
        return None, None
    if not os.path.isabs(raw):
        return None, f"[paths] data_dir in {ini} is not an absolute path, so nothing was removed"
    return Path(os.path.abspath(raw)), None


def _take_back(result: data_removal.Removal, path: Path, remove_one) -> None:
    """Remove ``path`` listed as left; on success move it to ``removed``."""
    entry = next(((left, why) for left, why in result.left if _key(left) == _key(path)), None)
    if entry is None:
        return
    try:
        remove_one(path)
    except OSError:
        return
    result.left.remove(entry)
    result.removed.append(path)


def _remove_folder(settings: Path, result: data_removal.Removal) -> None:
    """The settings folder, once nothing in it is listed as left."""
    inside = _key(settings) + os.sep
    if not any(_key(left).startswith(inside) for left, _why in result.left):
        _take_back(result, settings, os.rmdir)


def _remove_locked(settings: Path) -> data_removal.Removal:
    """Step 6, under the lock."""
    data, problem = data_root(Path(os.path.abspath(settings_file.settings_path())))
    if problem:
        return data_removal.Removal([], [(settings, problem)])
    return data_removal.remove_data(settings, data, keep_settings_names=(LAUNCHER_LOCK_NAME,))


def _close_leftovers(settings: Path) -> bool:
    """Step 5's second half; False while the recorded launcher runs (``leftovers.StillRunning``
    when something it left cannot be ended). Nothing is written to the record: it is removed."""
    record = leftovers.take_over(settings, report=print, persist=False)
    if record is not None:
        leftovers.require_closed(record)
    return record is not None


def remove(settings: Path) -> Optional[data_removal.Removal]:
    """Steps 4 to 7 for ``settings`` (absolute); ``None`` when Sethlans runs."""
    refusal = LINKED if is_link(settings) else (None if has_settings_sign(settings) else NO_SIGN)
    if refusal:
        return data_removal.Removal([], [(settings, refusal)])
    lock = acquire_single_instance_lock(settings)
    if lock is None:
        return None
    lock_file = settings / LAUNCHER_LOCK_NAME
    try:
        if not _close_leftovers(settings):
            return None
        result = _remove_locked(settings)
        if not WINDOWS:  # POSIX: the name goes while the lock is held, so no launcher takes a new one meanwhile
            _take_back(result, lock_file, os.unlink)
    finally:
        release_lock(lock)
    if WINDOWS:
        _take_back(result, lock_file, os.unlink)
    _remove_folder(settings, result)
    return result


def remove_login_entry(result: data_removal.Removal) -> data_removal.Removal:
    """Add this account's login entry to ``result``: removed, or left with the reason it could not go."""
    try:
        outcome = login_start.apply(False, custom_location=child_env.launched_with_custom_settings())
    except Exception as exc:  # noqa: BLE001 - the entry must never turn into an unforeseen stop
        outcome = login_result.failed(exc)
    if outcome.status == login_result.REMOVED:
        result.removed.append(outcome.where)
    elif outcome.status == login_result.FAILED:
        detail = outcome.note.removeprefix(login_result.FAILED_PREFIX)
        result.left.append(("the login entry", f"Could not remove the start-at-login entry: {detail}"))
    return result


def failures(result: data_removal.Removal) -> List[Tuple[Path, str]]:
    return [(path, why) for path, why in result.left if why not in NOT_FAILURES]


def report(result: data_removal.Removal) -> int:
    """Step 8 on stdout; the exit code."""
    for path in result.removed:
        print(f"Removed: {path}")
    if result.left:
        print(f"Left on disk ({len(result.left)}):")
        for path, why in result.left:
            print(f"  [LEFT] {path}: {why}")
    if failures(result):
        print(f"[ERROR] {len(failures(result))} item(s) could not be removed or were refused; see [LEFT] above.")
        return EXIT_LEFT
    print("Sethlans data removal finished.")
    return EXIT_DONE


def _payload(code: int, result: Optional[data_removal.Removal] = None, errors=()) -> Tuple[int, dict]:
    result = result or data_removal.Removal([], [])
    errors = list(errors) or [f"{path}: {why}" for path, why in failures(result)]
    return code, {"ok": code == EXIT_DONE, "removed": [str(path) for path in result.removed],
                  "left": [[str(path), why] for path, why in result.left], "errors": errors}


def _refused(message: str, entry: bool = False) -> Tuple[int, dict]:
    """A refusal; with ``entry`` the account's login entry still goes, like with a link or a foreign folder."""
    print(f"[ERROR] {message}")
    result = remove_login_entry(data_removal.Removal([], [])) if entry else None
    for path in result.removed if result else ():
        print(f"Removed: {path}")
    for path, why in result.left if result else ():
        print(f"  [LEFT] {path}: {why}")
    return _payload(EXIT_REFUSED, result, errors=[message])


def _run() -> Tuple[int, dict]:
    """Steps 2 to 8."""
    refusal = system_refusal()
    if refusal:
        return _refused(refusal)
    try:
        settings = Path(os.path.abspath(settings_file.get_settings_dir()))
        if not os.path.lexists(settings):
            print(f"No Sethlans data for this account: {settings} does not exist.")
            result = remove_login_entry(data_removal.Removal([], []))
            return _payload(report(result) if result.removed or result.left else EXIT_DONE, result)
        if not is_link(settings) and not os.path.isdir(settings):
            return _refused(f"The settings folder {settings} is not a folder. Nothing was removed.", entry=True)
        result = remove(settings)
    except leftovers.StillRunning as exc:
        return _refused(str(exc))
    except (OSError, ValueError) as exc:
        return _refused(f"Data removal could not run: {exc}", entry=True)
    if result is None:
        return _refused(RUNNING)
    return _payload(report(remove_login_entry(result)), result)


def _close(result_file: Optional[ResultFile], payload: Optional[dict]) -> bool:
    """Every path: the file holds a result (a failure when there is none) and is closed; False when it could not."""
    if result_file is None:
        return True
    try:
        result_file.write(payload if payload is not None else _payload(EXIT_REFUSED, errors=[UNFORESEEN])[1])
        return True
    except OSError as exc:
        print(f"[ERROR] The result file {result_file.path} could not be written ({exc}).")
        return False
    finally:
        result_file.close()


def run(result_path: Optional[str] = None) -> int:
    """``--remove-data`` (module doc); the exit code."""
    result_file = None
    if result_path is not None:
        try:
            result_file = ResultFile.create(result_path)
        except OSError as exc:
            print(f"[ERROR] The result file could not be created ({exc}). Nothing was removed.")
            return EXIT_REFUSED
    code, payload = EXIT_REFUSED, None
    try:
        code, payload = _run()
    finally:
        written = _close(result_file, payload)
    return code if written else EXIT_REFUSED
