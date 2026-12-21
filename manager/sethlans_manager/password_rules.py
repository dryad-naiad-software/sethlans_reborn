# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The password rule: one place for setup mode and the account endpoints (UR-AC-5).

Django's configured validators run for an unsaved ``User`` with the
username and email, plus a length ceiling so a huge body is never hashed.
``password_problems`` imports no ``workers`` code, so setup mode can use it.
"""
from typing import List

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.views.decorators.debug import sensitive_variables

MAX_PASSWORD_LENGTH = 4096
REQUIRED_TEXT = "A password is required."


@sensitive_variables("password")
def password_problems(password: object, username: str = "", email: str = "") -> List[str]:
    """Why password cannot be used (an empty list when it can)."""
    from django.contrib.auth.models import User

    if not isinstance(password, str) or not password:
        return [REQUIRED_TEXT]
    if len(password) > MAX_PASSWORD_LENGTH:
        return [f"The password is longer than {MAX_PASSWORD_LENGTH} characters."]
    try:
        validate_password(password, user=User(username=username or "", email=email or ""))
    except ValidationError as exc:
        return [str(message) for message in exc.messages]
    return []
