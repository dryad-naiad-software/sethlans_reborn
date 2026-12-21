# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The first admin's username, email and password-hash rules, shared by setup
mode and the first start.

Setup mode checks the username and writes it to ``[first_admin]``; the
first start reads it back and creates the account. Both go through
:func:`clean_username`, so a name setup accepts is written already
normalized and is never changed or refused at the first start.

Django's ``AbstractBaseUser.normalize_username`` (verified in Django
5.2.4 ``django/contrib/auth/base_user.py``) is NFKC
(``unicodedata.normalize("NFKC", username)``); it can change the length,
so the length rule runs on the normalized name.

:func:`hash_problems` checks a ready ``pbkdf2_sha256$`` hash: the first
start's check of ``[first_admin] password_hash`` (FR-FS-1) and setup
mode's check of an answers file's ``[admin] password_hash`` (FR-UA-2).
It imports no database code, so setup mode can use it.
"""
from typing import List, Tuple

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import get_hasher, identify_hasher, is_password_usable
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

__all__ = [
    "HASH_OUTDATED", "MAX_EMAIL_LENGTH", "MAX_USERNAME_LENGTH", "clean_username",
    "email_problems", "hash_problems", "username_problems",
]

MAX_USERNAME_LENGTH = 150
MAX_EMAIL_LENGTH = 254  # User.email's max_length
HASH_PREFIX = "pbkdf2_sha256$"
WORKER_PREFIX = "worker_"
HASH_OUTDATED = "the password hash does not match this manager's hasher settings"


def username_problems(username: str) -> list:
    """Why ``username`` cannot be an account name (empty list when it can)."""
    if not username:
        return ["the username is empty"]
    if len(username) > MAX_USERNAME_LENGTH:
        return [f"the username is longer than {MAX_USERNAME_LENGTH} characters"]
    try:
        UnicodeUsernameValidator()(username)
    except ValidationError as exc:
        return [str(message) for message in exc.messages]
    if username.lower().startswith(WORKER_PREFIX):
        return [f"the username cannot start with {WORKER_PREFIX} (that prefix belongs to worker agents)"]
    return []


def clean_username(raw: str) -> Tuple[str, List[str]]:
    """``raw`` stripped and normalized like Django does, and why it cannot be used."""
    username = get_user_model().normalize_username(raw.strip())
    return username, username_problems(username)


def email_problems(email: str, label: str = "the email address") -> list:
    """Why ``email`` cannot be the admin's email (empty list when it can, or is empty)."""
    if not email:
        return []
    if len(email) > MAX_EMAIL_LENGTH:
        return [f"{label} is longer than {MAX_EMAIL_LENGTH} characters"]
    try:
        validate_email(email)
    except ValidationError:
        return [f"{label} is not a valid email address"]
    return []


def hash_problems(password_hash: str) -> list:
    """Why ``password_hash`` cannot be the admin's stored password (empty list when it can).

    The exact prefix ``pbkdf2_sha256$``; decodable by its hasher; that
    hasher is the configured default; usable; a non-empty salt and hash;
    and the hasher would not update it (same iterations and salt size,
    :data:`HASH_OUTDATED`). At most one reason; it never holds the hash.
    """
    if not password_hash.startswith(HASH_PREFIX):
        return [f"the password hash does not start with {HASH_PREFIX}"]
    try:
        hasher = identify_hasher(password_hash)
        decoded = hasher.decode(password_hash)
    except ValueError:
        return ["the password hash has an unknown format"]
    if hasher.algorithm != get_hasher("default").algorithm:
        return ["the password hash is not made with the default hasher"]
    if not is_password_usable(password_hash):
        return ["the password hash is not usable"]
    if not decoded.get("salt") or not decoded.get("hash"):
        return ["the password hash has an empty salt or hash"]
    if hasher.must_update(password_hash):
        return [HASH_OUTDATED]
    return []
