# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The owner of everything a Sethlans process creates on Windows (#381).

Windows gives each new file and folder the process token's *default
owner*. For an elevated administrator that is ``BUILTIN\\Administrators``,
not the user, so a folder an elevated run made (the installer's
``/SETUP_FILE`` setup, or any run on an elevated GitHub runner) was later
refused as "another account's" by the exact-owner checks
(``owner_only_acl.is_owned_by_token_user``), which must stay strict: a
folder some other account owns is never taken over.

:func:`use_token_user_as_default_owner` sets the token's default owner
(``TOKEN_OWNER``) to the token's user, which Windows always allows. One
call at the start of each entry point (launcher, manager, worker) covers
every creation in that process, plain ``mkdir`` and third-party writers
(SQLite, Django) included, and every process it starts afterwards
(Caddy, the manager, the worker, Blender), since a child's token is a
copy of its parent's. The owner-only helpers already name the user as
owner in their security descriptor; this covers everything else.

It is called after the paths the elevated installer runs to write into
the install folder (``run_worker --list-unreal-editors``): a file there
must stay owned by Administrators, or the user could rewrite it.

Other systems have no such owner: there it does nothing. A failure is
logged as an error and the process goes on; the exact-owner checks then
still refuse what they would have refused. The windowed launcher has no
console, so it logs the kept failure again once its log is set up
(:func:`log_kept_failure`).

:func:`owner_group_sids` lists the token's enabled groups that may be the
owner of what it creates (``SE_GROUP_OWNER``; not deny-only):
Administrators when elevated, none otherwise.
``owner_only_acl.current_owner_sids`` adds them, so an elevated process
still counts an Administrators-owned object as its own (#228) once its
default owner is the user. The same holds where the local policy
"Default owner for objects created by members of the Administrators
group" is "Object creator": the default owner already is the user,
nothing is changed, and Administrators is still accepted, as in #228.
"""
from __future__ import annotations

import logging
import sys

logger = logging.getLogger(__name__)
_kept_failure: list = []  # the failure of this process's call, until log_kept_failure logs it again

_TOKEN_QUERY = 0x0008
_TOKEN_ADJUST_DEFAULT = 0x0080
_TOKEN_GROUPS_CLASS = 2
_TOKEN_OWNER_CLASS = 4
_SE_GROUP_ENABLED = 0x00000004
_SE_GROUP_OWNER = 0x00000008
_SE_GROUP_USE_FOR_DENY_ONLY = 0x00000010


def _set_token_owner(sid: str) -> None:
    """``SetTokenInformation(TokenOwner)`` on this process's token; raises ``OSError``."""
    from shared import owner_only_acl_win as win

    api = win._api()
    ctypes, wintypes = api['ctypes'], api['wintypes']
    advapi32, kernel32 = api['advapi32'], api['kernel32']
    psid = ctypes.c_void_p()
    if not advapi32.ConvertStringSidToSidW(sid, ctypes.byref(psid)):
        raise win._last_error(api, 'ConvertStringSidToSidW')
    token = wintypes.HANDLE()
    try:
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), _TOKEN_QUERY | _TOKEN_ADJUST_DEFAULT,
                                         ctypes.byref(token)):
            raise win._last_error(api, 'OpenProcessToken')
        owner = ctypes.c_void_p(psid.value)  # TOKEN_OWNER is one PSID
        if not advapi32.SetTokenInformation(token, _TOKEN_OWNER_CLASS, ctypes.byref(owner), ctypes.sizeof(owner)):
            raise win._last_error(api, 'SetTokenInformation(TokenOwner)')
    finally:
        if token:
            kernel32.CloseHandle(token)
        kernel32.LocalFree(psid)


def owner_group_sids() -> frozenset:
    """The token's enabled groups with ``SE_GROUP_OWNER``, not deny-only (Windows only; raises;
    ``owner_only_acl.current_owner_sids`` falls back to fewer owners)."""
    from shared import owner_only_acl_win as win

    api = win._api()
    ctypes, wintypes = api['ctypes'], api['wintypes']
    advapi32, kernel32 = api['advapi32'], api['kernel32']
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
        raise win._last_error(api, 'OpenProcessToken')
    try:
        size = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, _TOKEN_GROUPS_CLASS, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(max(size.value, 1))
        if not advapi32.GetTokenInformation(token, _TOKEN_GROUPS_CLASS, buf, size, ctypes.byref(size)):
            raise win._last_error(api, 'GetTokenInformation(TokenGroups)')

        class SidAndAttributes(ctypes.Structure):
            _fields_ = [('Sid', ctypes.c_void_p), ('Attributes', wintypes.DWORD)]

        count = ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0]
        # TOKEN_GROUPS: a DWORD count, then the array at pointer alignment
        groups = ctypes.cast(ctypes.addressof(buf) + ctypes.sizeof(ctypes.c_void_p),
                             ctypes.POINTER(SidAndAttributes))
        return frozenset(win._sid_to_string(api, groups[i].Sid) for i in range(count)
                         if _may_own(groups[i].Attributes))
    finally:
        kernel32.CloseHandle(token)


def _may_own(attributes: int) -> bool:
    wanted = _SE_GROUP_OWNER | _SE_GROUP_ENABLED
    return attributes & wanted == wanted and not attributes & _SE_GROUP_USE_FOR_DENY_ONLY


def _is_windows() -> bool:
    return sys.platform == "win32"


def _sids() -> tuple[str, str]:
    from shared import owner_only_acl_win as win

    return win.token_user_sid(), win.token_owner_sid()


FAILED = ("Could not make this account the owner of the files Sethlans creates (%s); a folder made now may "
          "later be refused as another account's")


def log_kept_failure() -> None:
    """Log this process's failure again (once), for a program whose first message had no log."""
    if _kept_failure:
        logger.error(FAILED, _kept_failure.pop())


def use_token_user_as_default_owner() -> bool:
    """Make the token's user the owner of what this process creates (module doc).

    True when the default owner was changed; False when it already was the
    user, off Windows, or after a logged failure. Never raises.
    """
    if not _is_windows():
        return False
    try:
        user, owner = _sids()
        if owner == user:
            return False
        _set_token_owner(user)
    except Exception as exc:  # noqa: BLE001 - never stops a start (module doc)
        _kept_failure[:] = [str(exc)]
        logger.error(FAILED, exc)
        return False
    logger.debug("New files and folders are now owned by %s, not %s", user, owner)
    return True
