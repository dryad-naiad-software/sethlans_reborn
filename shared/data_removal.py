# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Remove one account's Sethlans data on uninstall (FR-IN-5, AC-18), stdlib only.

:func:`remove_data` takes the settings folder and the data folder of the
account running it (the caller resolves them; no other account's folders
are ever looked for) and removes only the names Sethlans writes there
(owner decision 2026-11-29, Q2 a; the names are in
``shared.data_removal_names``):

* data folder: ``manager/``, ``worker/`` and the ``.sethlans-data`` marker,
  only when the marker is there as a plain file;
* settings folder: ``sethlans.ini``, the locks, ``setup/``, ``logs/``, the
  identity folders ``manager/`` and ``worker/`` (D7), the tray's request
  markers and the earlier setup's leftovers (FR-SM-7), only when the
  folder shows it is Sethlans's (``sethlans.ini`` or the marker as a plain
  file, or ``setup/`` holding the setup token or the launcher state);
  plus the marker when it is also the data folder.

The marker goes last, and stays when anything before it in that folder
stayed, so a second run still finds the folder. Then each folder is
removed with a non-recursive ``rmdir``, so it stays when anything else is
in it. The same rules hold whether the data folder is the settings folder
(the default) or not.

A folder is refused, and nothing in it touched, when it is relative, a
file-system root, inside a system folder or the install folder, under a
parent another account owns or a planted link (``shared.data_folder_rules``),
a link or junction itself, owned by another account, or changeable by
another account (``shared.answers_trust.write_problems``; this also keeps
anyone else from swapping a folder inside it for a junction while
``shutil.rmtree`` walks it, which on Windows is not safe against that).
Links are never followed: a link among the names is removed as a link,
and ``rmtree`` removes links inside a folder without entering them. A
name that holds the other folder (as given or resolved, planned or
refused; e.g. a data folder ``<settings>/manager``) is kept.

The result lists what was removed and what was left with a reason (the
uninstaller prints both); nothing raises for a file that could not go.
"""
import os
import shutil
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

from shared import owner_only_acl
from shared.answers_trust import error_reason, folder_access, trusted_accounts, write_problems
from shared.data_folder_rules import forms, is_link, is_under, location_problems, parent_problems
from shared.data_removal_names import (  # noqa: F401 - settings_names is part of this module's API
    COMPONENTS, MARKER_NAME, has_settings_sign, plain_file, settings_names,
)

FOREIGN = "not a Sethlans file, so it was kept"
HOLDS_ROOT = "holds the other Sethlans folder, so it was kept"
MARKER_KEPT = "kept so that a later removal still finds this folder, because something in it stayed"
KEPT = "kept, because other files are in it"


class Removal(NamedTuple):
    """What :func:`remove_data` removed, and what it left with the reason."""
    removed: List[Path]
    left: List[Tuple[Path, str]]


def _key(path: Path) -> str:
    return os.path.normcase(str(path))


def _same(first: Path, second: Path) -> bool:
    """One folder, by name or (both existing) by file identity, e.g. a short and a long Windows name."""
    if _key(first) == _key(second):
        return True
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def _leave(result: Removal, path: Path, reason: str) -> None:
    """List ``path`` as left, once (the first reason wins)."""
    if _key(path) not in {_key(left) for left, _reason in result.left}:
        result.left.append((path, reason))


def _changeable_by_others(root: Path) -> List[str]:
    try:
        return write_problems(folder_access(root), f"The folder {root}", trusted_accounts())
    except OSError as exc:
        return [f"The folder {root} could not be checked ({error_reason(exc)})."]


def _root_refusal(root: Path) -> Optional[str]:
    """Why nothing in ``root`` may be touched, or ``None``."""
    if not root.is_absolute():
        return "not an absolute path, so nothing in it was removed"
    problems = location_problems(str(root)) or parent_problems(root)
    if not problems and is_link(root):
        return "a link or junction, so nothing in it was removed"
    if not problems and not owner_only_acl.is_owned_by_current_user(root):
        return "owned by another account, so nothing in it was removed"
    problems = problems or _changeable_by_others(root)
    return f"refused, nothing in it was removed: {problems[0]}" if problems else None


def _remove_link(path: Path) -> None:
    """Remove the link itself (a directory link or junction needs ``rmdir`` on Windows)."""
    try:
        os.unlink(path)
    except (IsADirectoryError, PermissionError):
        os.rmdir(path)


def _remove(path: Path) -> Optional[str]:
    """Remove one entry without following a link; the reason it stayed, or ``None``."""
    errors: List[Tuple[str, BaseException]] = []
    try:
        if is_link(path):
            _remove_link(path)
        elif path.is_dir():
            shutil.rmtree(path, onexc=lambda _func, failed, exc: errors.append((failed, exc)))
        else:
            os.unlink(path)
    except OSError as exc:
        return f"could not be removed ({error_reason(exc)})"
    if errors:
        failed, exc = errors[0]
        why = error_reason(exc) if isinstance(exc, OSError) else type(exc).__name__
        return f"could not be removed completely ({why}: {failed})"
    return None


def _holds(path: Path, others: List[Path]) -> bool:
    """True when another root is ``path`` or inside it, comparing given and resolved forms."""
    return any(is_under(other_form, form) for other in others for other_form in forms(other) for form in forms(path))


def _clear_one(path: Path, others: List[Path], kept: bool, result: Removal) -> bool:
    """Remove one known name; True when something stayed (it or anything before it)."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return kept
    except OSError as exc:
        _leave(result, path, f"could not be checked ({error_reason(exc)})")
        return True
    if path.name == MARKER_NAME and kept:
        _leave(result, path, MARKER_KEPT)
        return True
    if _holds(path, others):
        _leave(result, path, HOLDS_ROOT)
        return True
    failure = _remove(path)
    if failure:
        _leave(result, path, failure)
        return True
    result.removed.append(path)
    return kept


def _clear(root: Path, names, others: List[Path], result: Removal) -> None:
    kept = False
    for name in names:  # the marker is always last
        kept = _clear_one(root / name, others, kept, result)


def _present(root: Path) -> bool:
    return not root.is_absolute() or root.exists() or is_link(root)


def _plan(settings: Path, data: Path, same: bool, result: Removal,
          keep: Tuple[str, ...] = ()) -> Dict[str, Tuple[Path, Tuple[str, ...]]]:
    """The roots to clear and their names (less ``keep``); refused roots go to ``left`` here."""
    names = tuple(name for name in settings_names() if name not in keep)
    wanted = [(settings, names + ((MARKER_NAME,) if same else ()), "settings")]
    if not same:
        wanted.insert(0, (data, (*COMPONENTS, MARKER_NAME), "data"))
    plan = {}
    for root, names, kind in wanted:
        if not _present(root):
            continue
        refusal = _root_refusal(root)
        if refusal is None and kind == "data" and not plain_file(root / MARKER_NAME):
            refusal = f"has no {MARKER_NAME} marker, so nothing in it was removed"
        if refusal is None and kind == "settings" and not has_settings_sign(root):
            refusal = "has no Sethlans settings file, marker or setup state, so nothing in it was removed"
        if refusal:
            _leave(result, root, refusal)
        else:
            plan[_key(root)] = (root, names)
    return plan


def _has_entries(folder: Path) -> bool:
    try:
        with os.scandir(folder) as entries:
            return next(entries, None) is not None
    except OSError:
        return False


def _list_kept(root: Path, roots: Dict[str, Tuple[Path, tuple]], result: Removal, why: str) -> None:
    _leave(result, root, why)
    try:
        with os.scandir(root) as scan:
            entries = sorted(scan, key=lambda entry: entry.name)
    except OSError:
        return
    for entry in entries:
        if _key(Path(entry.path)) not in roots:
            _leave(result, Path(entry.path), FOREIGN)


def _remove_roots(roots: Dict[str, Tuple[Path, tuple]], result: Removal) -> None:
    """Non-recursive ``rmdir`` of each cleared root, the deepest first; list what keeps one."""
    for root, _names in sorted(roots.values(), key=lambda item: len(item[0].parts), reverse=True):
        try:
            os.rmdir(root)
        except FileNotFoundError:
            continue
        except OSError as exc:
            _list_kept(root, roots, result, KEPT if _has_entries(root) else f"could not be removed ({error_reason(exc)})")
            continue
        result.removed.append(root)


def remove_data(settings_dir, data_root=None, *, keep_settings_names=()) -> Removal:
    """Remove this account's Sethlans data (module doc); ``data_root`` None: the settings folder.

    Both folders are taken as given (normalised, not resolved). Returns
    :class:`Removal`; ``left`` names every folder or entry that stayed:
    refused folders, entries that could not be removed and foreign files.
    ``keep_settings_names`` are settings-folder names the caller removes
    itself afterwards (the launcher's lock file, held while this runs);
    they are listed as left like any other entry.
    """
    settings = Path(os.path.normpath(os.fspath(settings_dir)))
    data = settings if data_root is None else Path(os.path.normpath(os.fspath(data_root)))
    same = _same(data, settings)
    result = Removal([], [])
    roots = [settings] if same else [data, settings]
    present = [root for root in roots if root.is_absolute() and _present(root)]
    plan = _plan(settings, data, same, result, tuple(keep_settings_names))
    for root, names in plan.values():
        _clear(root, names, [other for other in present if not _same(other, root)], result)
    _remove_roots(plan, result)
    return result
