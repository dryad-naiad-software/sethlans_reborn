# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Is a configured Unreal Engine folder usable on a POSIX worker? (#749, UL-ENG-1, UL-ENG-3)

There is no launcher list: an engine comes only from ``engine_paths``. It is
accepted when

* the folder, every folder above it and its programs folder pass
  ``folder_rights`` and are on a local disk; from the engine folder down no
  folder may be open to others, not even a sticky one;
* every file directly in the programs folder, the shared libraries of the
  editor too, belongs to root or the worker, and nobody else may write to it;
* ``Engine/Build/Build.version`` and the editor exist, and the editor and its
  helper programs are regular files the worker may run;
* none of them has a set-user-id or set-group-id bit or a file capability:
  Unreal reads ``HOME`` and ``TMPDIR`` with ``secure_getenv``
  (``UnixPlatformProcess.cpp:271, 333``), which gives nothing for such a
  program, so it would use the real home folder.

**Known limit:** the rest of the engine (plugins, content, scripts, settings,
folders below the programs folder) is not walked, hundreds of thousands of
files. An engine that others may change there is not noticed; it should belong
to root or the worker as a whole.

``examine`` returns ``(folder, '')`` or ``('', reason)``.
"""
import re
import stat
from typing import Optional, Tuple

from sethlans_worker_agent.unreal_executor import folder_rights, posix_facts, system_table

BUILD_VERSION = ('Engine', 'Build', 'Build.version')
_ABSOLUTE = re.compile(r'/[^\\"\x00-\x1f\x7f]+')  # spaces are fine
_SET_ID = stat.S_ISUID | stat.S_ISGID
_ANY_EXECUTE = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
NO_ENGINE_FILES = "no Unreal Engine in this folder (Engine/Build/Build.version or the editor program is missing)"


def examine(candidate: str, record: system_table.SystemRecord,
            facts: Optional[posix_facts.PosixFacts] = None) -> Tuple[str, str]:
    """Check one configured folder. Never raises ``OSError``."""
    facts = facts or posix_facts.current
    if not _ABSOLUTE.fullmatch(candidate) or any(part in ('.', '..') for part in candidate.split('/')):
        return '', "the engine path must be a full path without '.', '..', quotes or backslashes"
    try:
        root, exists = folder_rights.check_way(candidate, facts)
        reason = _folder_reason(facts, root, record) if exists else NO_ENGINE_FILES
    except folder_rights.RightsError as exc:
        reason = str(exc)
    except OSError as exc:
        reason = f"the engine folder cannot be checked ({type(exc).__name__})"
    return ('', reason) if reason else (root, '')


def _folder_reason(facts, root: str, record: system_table.SystemRecord) -> str:
    """Why the engine in ``root`` must not be used, or ``''``."""
    programs = {program[:-1] for program in record.engine_programs}
    for parts in sorted(programs | {BUILD_VERSION[:-1]}):  # everything from the engine folder down to its programs
        folder = '/'.join((root,) + parts)
        if not folder_rights.check_way(folder, facts, follow_links=False, strict_from=root)[1]:
            return NO_ENGINE_FILES
    if not _is_file(facts, root, BUILD_VERSION) or not _is_file(facts, root, record.editor):
        return NO_ENGINE_FILES
    for parts in sorted(programs):
        folder_rights.check_files('/'.join((root,) + parts), facts)
    return next(filter(None, (_program_reason(facts, root, program) for program in record.engine_programs)), '')


def _is_file(facts, root: str, parts) -> bool:
    try:
        return stat.S_ISREG(facts.lstat('/'.join((root,) + parts)).st_mode)
    except FileNotFoundError:
        return False


def _program_reason(facts, root: str, parts) -> str:
    """Why the program ``parts`` below ``root`` must not be used, or ``''``."""
    name, path = parts[-1], '/'.join((root,) + parts)
    if not _is_file(facts, root, parts):
        return f"{name} is missing in the engine folder"
    mode = facts.lstat(path).st_mode
    if mode & _SET_ID:
        return f"{name} has a set-user-id or set-group-id bit; remove it: chmod ug-s \"{path}\""
    if facts.has_capability(path):
        return f"{name} has file capabilities; remove them: sudo setcap -r \"{path}\""
    if not mode & _ANY_EXECUTE:
        return f"{name} is not executable; make it executable: chmod +x \"{path}\""
    if not facts.may_execute(path):
        return f"the worker's account may not run {name}; check its rights and that the disk allows programs"
    return ''
