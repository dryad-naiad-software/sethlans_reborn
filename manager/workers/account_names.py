# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Usernames and their keys (UR-AC-4).

A new username is ASCII only: 3 to 32 of letters, digits, ``.``, ``_`` and
``-``. ``Account.username_key`` (the name in lower case) decides which
names are taken, so ``Ann`` and ``ann`` cannot both exist. The prefix
``worker_`` belongs to worker agents and is refused in any case. The
first admin is checked by ``sethlans_manager.admin_fields`` (older, longer names stay
valid there; a new first admin cannot be named ``worker_...`` either).
"""
import re

USERNAME_RE = re.compile(r'[A-Za-z0-9._-]{3,32}')
RESERVED_PREFIX = 'worker_'
USERNAME_RULE = "A username has 3 to 32 letters, digits, dots, underscores or hyphens."
RESERVED_TEXT = f"A username cannot start with {RESERVED_PREFIX}."
KEY_LENGTH = 150


def username_key(username: str) -> str:
    """The key that decides whether a username is taken."""
    return username.lower()[:KEY_LENGTH]


def is_account_candidate(user) -> bool:
    """A person gets an ``Account``: a usable password, unless a non-staff user in the worker prefix
    (a leftover service user)."""
    if not user.has_usable_password():
        return False
    return user.is_staff or not user.username.lower().startswith(RESERVED_PREFIX)


def new_username_problems(username) -> list:
    """Why username cannot be a new account's name (an empty list when it can)."""
    if not isinstance(username, str) or USERNAME_RE.fullmatch(username) is None:
        return [USERNAME_RULE]
    if username.lower().startswith(RESERVED_PREFIX):
        return [RESERVED_TEXT]
    return []
