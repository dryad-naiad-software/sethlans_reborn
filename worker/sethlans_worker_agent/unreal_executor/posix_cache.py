# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The rules for ``CACHE_DIR`` on a POSIX worker (#749, UL-CMD-1, UL-ENG-3).

``cache_dir`` uses these in place of its drive-letter and fixed-disk rules:

* ``check_text``: the path as written, before anything touches it. It must
  match the table's pattern in full, with no ``.`` or ``..`` part, no ``//``
  and no ``/`` at the end. It is not normalized first: what is refused is
  told to the user, not silently changed.
* ``check_place``: a local disk, no link, and folder rights down to the cache, whose own rights ``cache_dir`` sets.
* ``make_parents``: missing folders above the cache, one by one, 0755 less
  what the umask removes. ``check_place`` runs again after it.

The profile's ``run`` folder holds sockets, whose path must stay under 108
bytes (``unix(7)``); ``MAX_RUN_LENGTH`` leaves 14 for a name
in it. The longest of all slots' folders counts.
"""
from typing import Optional

from sethlans_worker_agent import mount_table
from sethlans_worker_agent.project_archive.cache_root import CacheDirError
from sethlans_worker_agent.unreal_executor import folder_rights, posix_facts, system_table

MAX_RUN_LENGTH = 92
PARENT_MODE = 0o755
RUN_VARIABLE = 'XDG_RUNTIME_DIR'
INVALID = "invalid SETHLANS_UNREAL_CACHE_DIR, "


def check_text(path: str, record: system_table.SystemRecord, longest_profile: str, max_length: int) -> None:
    """Raise ``CacheDirError`` unless ``path`` may be the cache folder. ``longest_profile`` is the last slot's."""
    if len(path) > max_length:
        raise CacheDirError(INVALID + f"longer than {max_length} characters")
    if path == '/':
        raise CacheDirError(INVALID + "it must be a folder below /")
    if not record.cache_path.fullmatch(path):
        raise CacheDirError(INVALID + "it must be a full path using only letters, digits, '_', '.', '-' and '/' "
                            "(no spaces, quotes, commas or semicolons)")
    if any(part in ('', '.', '..') for part in path[1:].split('/')):
        raise CacheDirError(INVALID + "it must not contain '.' or '..' parts, '//' or a '/' at the end")
    run = record.isolation(longest_profile)[RUN_VARIABLE]
    if len(run) > MAX_RUN_LENGTH:
        most = len(path) - (len(run) - MAX_RUN_LENGTH)
        raise CacheDirError(INVALID + f"longer than {most} characters, too long for the sockets Unreal's "
                            "libraries make in it")


def check_place(path: str, facts: Optional[posix_facts.PosixFacts] = None) -> bool:
    """Raise ``CacheDirError`` unless the way to ``path`` is safe; returns whether it exists."""
    try:
        return folder_rights.check_way(path, facts, follow_links=False, judge_last=False)[1]
    except folder_rights.LinkError as exc:
        raise CacheDirError(INVALID + f"it or a parent folder is a link ({exc})") from exc
    except folder_rights.RightsError as exc:
        raise CacheDirError(f"the Unreal cache folder cannot be used: {exc}") from exc
    except OSError as exc:
        raise CacheDirError(f"SETHLANS_UNREAL_CACHE_DIR cannot be checked ({type(exc).__name__})") from exc


def make_parents(path: str, facts: Optional[posix_facts.PosixFacts] = None) -> None:
    """Create the missing folders above ``path``. Raises ``OSError``."""
    facts = facts or posix_facts.current
    for folder in mount_table.prefixes(path)[:-1]:
        try:
            facts.lstat(folder)
        except FileNotFoundError:
            try:
                facts.mkdir(folder, PARENT_MODE)
            except FileExistsError:
                pass  # made by someone else just now; check_place judges it
