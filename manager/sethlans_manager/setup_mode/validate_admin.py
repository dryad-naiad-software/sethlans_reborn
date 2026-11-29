# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Admin section (FR-WZ-5, FR-WZ-6, FR-WZ-11; D6).

* ``keep_existing: true`` keeps the database's admin accounts and makes
  none; the database must hold at least one superuser.
* Otherwise a new first admin: username (1-150 characters of Django's
  username set, normalized and checked by ``admin_fields.clean_username``
  exactly as the first start does, and written normalized), optional email, a password that passes Django's
  configured validators for an unsaved ``User`` with that username and
  email. A username already in the database needs
  ``replace_password: true``, else the submit is refused on the username.
* The password is hashed here with ``make_password`` (the default
  hasher, ``pbkdf2_sha256``); only the hash leaves this module.
* Unattended setup only (``hash_allowed``, from ``Context.answers_file``):
  ``password_hash`` in place of ``password`` (an answers file's ``[admin]
  password_hash``, made by ``run_manager --hash-password``, FR-UA-2):
  checked by ``admin_fields.hash_problems``, the same check the first
  start makes, and written as it is. Django's password validators cannot
  run on a hash; ``--hash-password`` ran them when it made it. Giving both
  is refused. The setup page never allows it: there ``password_hash`` is
  ignored, and the password is required and checked (FR-WZ-6).
"""
from typing import Dict, Optional

from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.views.decorators.debug import sensitive_variables

from sethlans_manager.admin_fields import MAX_USERNAME_LENGTH, clean_username, hash_problems
from sethlans_manager.setup_mode import fields
from sethlans_manager.setup_mode.db_probe import AdminAccounts

ACCOUNT_EXISTS = "This account exists. Replace its password?"
ACCOUNT_EXISTS_CODE = "account_exists"
NO_ACCOUNT_TO_KEEP = "The chosen database has no admin account to keep."
NO_ACCOUNT_TO_KEEP_CODE = "no_account_to_keep"
MAX_PASSWORD_LENGTH = 4096
MAX_HASH_LENGTH = 512
BOTH_GIVEN = "Give the password or its hash (password_hash), not both."
HASH_HINT = "Make it with run_manager --hash-password."


def _messages(exc: ValidationError):
    return [str(message) for message in exc.messages]


def _username(admin: dict, errors: fields.Errors) -> Optional[str]:
    """The username normalized as the first start will (``clean_username``), or ``None``."""
    username = fields.text(admin, "username", "admin.username", errors, required=True, max_length=MAX_USERNAME_LENGTH,
                           label="The username")
    if username:
        username, problems = clean_username(username)
        for message in problems:
            errors.add("admin.username", message)
        if problems:
            return None
    return username


def _email(admin: dict, errors: fields.Errors) -> str:
    email = fields.text(admin, "email", "admin.email", errors, max_length=254, label="The email address")
    if email:
        try:
            validate_email(email)
        except ValidationError:
            errors.add("admin.email", "Enter a valid email address or leave it empty.")
    return email or ""


@sensitive_variables("admin", "password")
def check_password(password: object, username: str, email: str, field: str, errors: fields.Errors) -> bool:
    """Django's configured validators for an unsaved ``User`` (FR-WZ-6)."""
    from django.contrib.auth.models import User

    if not isinstance(password, str) or not password:
        errors.add(field, "A password is required.")
        return False
    if len(password) > MAX_PASSWORD_LENGTH:
        errors.add(field, f"The password is longer than {MAX_PASSWORD_LENGTH} characters.")
        return False
    try:
        validate_password(password, user=User(username=username or "", email=email or ""))
    except ValidationError as exc:
        for message in _messages(exc):
            errors.add(field, message)
        return False
    return True


@sensitive_variables("admin", "password_hash")
def _given_hash(admin: dict, errors: fields.Errors) -> Optional[str]:
    """The checked ``password_hash`` (one is given), or ``None`` after an error."""
    password_hash = fields.text(admin, "password_hash", "admin.password_hash", errors, required=True,
                                max_length=MAX_HASH_LENGTH, label="The password hash")
    if password_hash is None:
        return None
    if admin.get("password") not in (None, ""):
        errors.add("admin.password_hash", BOTH_GIVEN)
        return None
    problems = hash_problems(password_hash)
    if problems:
        errors.add("admin.password_hash", f"{problems[0][0].upper()}{problems[0][1:]}. {HASH_HINT}")
        return None
    return password_hash


@sensitive_variables("admin", "password", "password_hash")
def _password_hash(admin: dict, username: Optional[str], email: str, errors: fields.Errors, hash_allowed: bool):
    """``(ok, hash or None)``: a given hash (unattended only) is checked; a password is checked (hashed later)."""
    if hash_allowed and admin.get("password_hash") not in (None, ""):
        password_hash = _given_hash(admin, errors)
        return password_hash is not None, password_hash
    return check_password(admin.get("password"), username, email, "admin.password", errors), None


@sensitive_variables("answers", "admin", "password", "password_hash")
def first_admin(answers: dict, accounts: Optional[AdminAccounts],
                errors: fields.Errors, hash_allowed: bool = False) -> Optional[Dict[str, str]]:
    """The ``[first_admin]`` keys, or ``None`` when the existing admins are kept.

    ``hash_allowed`` (unattended setup only) lets ``password_hash`` stand
    in for the password (module doc).

    ``accounts`` is ``None`` when the database could not be read; the
    account checks are then skipped (the database already has an error).
    """
    admin = fields.section(answers, "admin", errors)
    if fields.boolean(admin, "keep_existing", "admin.keep_existing", errors, default=False):
        if accounts is not None and not accounts.accounts_exist:
            errors.add("admin.keep_existing", NO_ACCOUNT_TO_KEEP, NO_ACCOUNT_TO_KEEP_CODE)
        return None
    username = _username(admin, errors)
    email = _email(admin, errors)
    replace = fields.boolean(admin, "replace_password", "admin.replace_password", errors, default=False)
    valid, password_hash = _password_hash(admin, username, email, errors, hash_allowed)
    if username and accounts is not None and accounts.username_exists and not replace:
        errors.add("admin.username", ACCOUNT_EXISTS, ACCOUNT_EXISTS_CODE)
    if errors or not valid or not username:
        return None  # no plan is made after any error, so nothing is hashed
    exists = bool(accounts and accounts.username_exists)
    return {
        "username": username,
        "email": email,
        "password_hash": password_hash or make_password(admin["password"]),
        "replace_password": "true" if (replace and exists) else "false",
    }
