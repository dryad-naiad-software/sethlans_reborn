# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Owner-only rights given back to Sethlans's own secret files at a start.

A file copied back from a backup has only the rights of the folder it lands
in, so other accounts may read it. Each program calls this at its start for
the files it uses:

* launcher and manager: ``sethlans.ini`` (:func:`restore_settings_file`)
* manager: ``secret_key``, the key of its own self-signed certificate and its
  database file (``sethlans_manager.db_file_rights``)
* worker: ``config.json`` and the key of its own self-signed certificate
* launcher: the settings folder's ``setup`` and ``logs`` folders, which are
  Sethlans's alone (:func:`restore_owner_only_dir`, #939)

The settings folder itself is not changed, only reported when it is not
owner-only: an administrator may have chosen it (``SETHLANS_SETTINGS_DIR``) or
shared it on purpose, and on Windows new rights on it would pass on to
everything below it, pictures and scenes included.

Left alone: a missing file, a link, anything but a regular file, a file only
its owner can use already, and a file of another account. The last gets one
warning when others may read it: only ``sethlans.ini`` is refused when it is
read, the others are used. Root (POSIX) limits such a file all the same, except
a database in use, to the account that owns it; the owner never changes.

Files an administrator keeps elsewhere are never passed in:
certificates named by ``[tls]`` or the worker's own TLS settings, and a
``sethlans.ini`` outside the settings folder (``SETHLANS_SETTINGS_FILE``, a
source checkout), which other tools may read on purpose.

Nothing here stops a start: a failure is one warning with the path.
"""
import logging
import os
import stat
from pathlib import Path

from shared import owner_only_acl, settings_file
from shared.data_folder_rules import is_link
from shared.settings_file_io import first_report_of, make_owner_only

logger = logging.getLogger(__name__)

_ACCESS_ALLOWED_ACE_TYPE = 0
_OWNER_RIGHTS_SID = "S-1-3-4"
_NOT_LIMITED = "Could not limit %s to its owner; other accounts may be able to read it (%s)."


def restore_owner_only(path, *, in_use: bool = False, quiet: bool = False) -> bool:
    """Make ``path`` owner-only again when others can use it; True when only its owner can use it now.

    Never raises for a file problem. ``in_use``: this process may have the
    file open as a database. ``quiet``: the log gets debug lines only.
    """
    path = Path(path)
    say = logger.debug if quiet else logger.warning
    try:
        found = os.lstat(path)
        if not stat.S_ISREG(found.st_mode) or is_link(path):
            return False
        # in_use: chmod by path follows links
        if (in_use or not _is_root()) and not owner_only_acl.is_owned_by_current_user(path):
            _say_not_ours(path, found, say)
            return False
        if os.name == "nt":
            changed = _restore_windows(path)
        elif in_use:
            changed = _restore_posix_in_use(path, found)
        else:
            changed = _restore_posix(path)
    except FileNotFoundError:
        return False
    except OSError as exc:
        say(_NOT_LIMITED, path, type(exc).__name__)
        return False
    if changed and not quiet:
        logger.info("Limited %s to its owner again.", path)
    return True


def restore_owner_only_dir(path) -> bool:
    """:func:`restore_owner_only` for a folder that only Sethlans uses, and only one this account owns.

    Exact (``verify_owner_only``), as the programs that use the folder are:
    rights that only come from the folder above do not count.
    """
    path = Path(path)
    try:
        found = os.lstat(path)
        if not stat.S_ISDIR(found.st_mode) or is_link(path):
            return False
        if not owner_only_acl.is_owned_by_current_user(path):
            _say_not_ours(path, found, logger.warning)
            return False
        if owner_only_acl.verify_owner_only(path):
            return True
        if os.name == "nt":
            make_owner_only(path)
        else:
            _restore_posix_dir(path)
    except FileNotFoundError:
        return False
    except OSError as exc:
        first_report_of(path)  # this is the one warning about it
        logger.warning(_NOT_LIMITED, path, type(exc).__name__)
        return False
    logger.info("Limited %s to its owner again.", path)
    return True


def _restore_posix_dir(path: Path) -> None:
    """``fchmod`` on a descriptor that cannot be a link."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        if os.fstat(fd).st_uid != os.geteuid():
            raise PermissionError(f"{path} belongs to another account")
        os.fchmod(fd, 0o700)
        _require_private(path, os.fstat(fd))
    finally:
        os.close(fd)


def _is_root() -> bool:
    """POSIX root: it may limit a file to the account that owns it; the owner stays the same."""
    return os.name != "nt" and os.geteuid() == 0


def _say_not_ours(path: Path, found: os.stat_result, say) -> None:
    if os.name != "nt" and stat.S_IMODE(found.st_mode) & 0o077 == 0:
        return  # its owner keeps it private already
    if owner_only_acl.is_owned_by_everyone(path):
        say(_NOT_LIMITED, path, "the drive keeps no file owners")
        return
    say("%s belongs to another account, so its rights were left as they are; "
        "other accounts may be able to read it.", path)


def restore_settings_file() -> None:
    """:func:`restore_owner_only` for ``sethlans.ini``, only when it lies in the settings folder."""
    path = settings_file.settings_path()
    if _same_folder(path.parent, settings_file.get_settings_dir()):
        restore_owner_only(path)


def _same_folder(one: Path, other: Path) -> bool:
    return os.path.normcase(os.path.abspath(one)) == os.path.normcase(os.path.abspath(other))


def _restore_windows(path: Path) -> bool:
    if _only_owner_has_access(path):
        return False
    make_owner_only(path)
    return True


def _only_owner_has_access(path: Path) -> bool:
    """True when this user owns ``path`` and nobody but the user and SYSTEM is in its DACL.

    Looser than ``verify_owner_only`` on purpose: files written through
    ``icacls`` name the user alone, and an older ``config.json`` inherits the
    same from its restricted folder. Both are fine and must not be written again.
    """
    user = owner_only_acl.current_user_sid()
    _protected, owner, aces = owner_only_acl._win_read_security(os.fspath(path))
    if owner != user or aces is None:  # None: no DACL at all, open to everyone
        return False
    sids = {sid if kind == _ACCESS_ALLOWED_ACE_TYPE else "" for kind, _flags, sid in aces}
    return user in sids and sids <= {user, owner_only_acl.SYSTEM_SID, _OWNER_RIGHTS_SID}


def _restore_posix_in_use(path: Path, found: os.stat_result) -> bool:
    """``chmod`` by path: closing any descriptor of a file drops the locks SQLite holds on it in this process."""
    if stat.S_IMODE(found.st_mode) & 0o077 == 0:
        return False
    os.chmod(path, 0o600)
    _require_private(path, os.lstat(path))
    return True


def _require_private(path: Path, found: os.stat_result) -> None:
    """Some mounts accept a ``chmod`` and change nothing."""
    if stat.S_IMODE(found.st_mode) & 0o077:
        raise PermissionError(f"The rights of {path} did not change")


def _restore_posix(path: Path) -> bool:
    """``fchmod`` on a descriptor that cannot be a link, checked again after the open."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        found = os.fstat(fd)
        if not stat.S_ISREG(found.st_mode):
            return False
        if found.st_uid != os.geteuid() and not _is_root():
            logger.warning("%s belongs to another account, so its rights were left as they are; "
                           "other accounts may be able to read it.", path)
            return False
        if stat.S_IMODE(found.st_mode) & 0o077 == 0:
            return False
        os.fchmod(fd, 0o600)
        _require_private(path, os.fstat(fd))
        return True
    finally:
        os.close(fd)
