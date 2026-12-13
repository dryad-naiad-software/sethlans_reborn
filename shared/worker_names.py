# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker name rule (worker management WM-NM-3), for the manager and the worker.

One rule serves every path (setup page, worker page, env, enrollment,
heartbeat, admin rename): trim, collapse runs of spaces, then a full match of
``[A-Za-z0-9 ._()-]{1,63}`` with at least one character that is not ``.`` or
a space. The manager's ``workers/services/worker_names.py`` builds its
uniqueness and suffix helpers on these functions; the worker checks and
cleans a name with them before it writes a name request.
"""
import re

MAX_NAME_LENGTH = 63
NAME_RULE_MESSAGE = (
    "A worker name has 1 to 63 characters: letters, digits, spaces and . _ ( ) -, "
    "and at least one that is not a dot or a space."
)

_NAME_RE = re.compile(r'[A-Za-z0-9 ._()-]{1,63}', re.ASCII)
_SPACES_RE = re.compile(r' +')
_OUTSIDE_RE = re.compile(r'[^A-Za-z0-9 ._()-]')
WORKER_NAME_FALLBACK = 'worker'


def tidy(text):
    """Trim leading and trailing spaces and collapse each run of spaces to one."""
    return _SPACES_RE.sub(' ', text.strip(' '))


def has_real_character(text):
    """Whether ``text`` has a character that is not ``.`` or a space."""
    return any(char not in '. ' for char in text)


def clean_worker_name(value):
    """Return the cleaned name, or ``None`` when ``value`` breaks the rule.

    Anything that is not a ``str`` (a number, a list, ``None``) is refused.
    """
    if not isinstance(value, str):
        return None
    cleaned = tidy(value)
    if _NAME_RE.fullmatch(cleaned) is None or not has_real_character(cleaned):
        return None
    return cleaned


def is_clean_name(value):
    """Whether ``value`` is already a cleaned name (what the manager signs and stores)."""
    return clean_worker_name(value) == value and isinstance(value, str)


def name_from_hostname(hostname):
    """Return a name made from an already cleaned hostname (WM-NM-4).

    Characters outside the rule become ``-``, then the trimming and
    collapsing, cut to 63; ``worker`` when nothing but dots and spaces is
    left.
    """
    text = tidy(_OUTSIDE_RE.sub('-', hostname if isinstance(hostname, str) else ''))
    text = text[:MAX_NAME_LENGTH].rstrip(' ')
    return text if has_real_character(text) else WORKER_NAME_FALLBACK
