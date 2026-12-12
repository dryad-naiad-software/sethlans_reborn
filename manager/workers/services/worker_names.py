# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker name rule (worker management WM-NM-3, WM-NM-4).

A worker's name is a label shown everywhere; the hostname is only
information.  One rule serves every path (setup page, worker page, env,
enrollment, heartbeat, admin rename): trim, collapse runs of spaces, then a
full match of ``[A-Za-z0-9 ._()-]{1,63}`` with at least one character that
is not ``.`` or a space.  Uniqueness is case-insensitive through
``name_key`` (the cleaned name's ``casefold()``).

These are pure functions, plus one query helper (``free_name``).  The
insert and savepoint logic that uses them is enrollment's.  ``0042`` carries
its own frozen copy of the cleaning and suffix rule and never imports this
module.
"""

import re

MAX_NAME_LENGTH = 63
MAX_SUFFIX = 999
WORKER_NAME_FALLBACK = 'worker'
NAME_RULE_MESSAGE = (
    "A worker name has 1 to 63 characters: letters, digits, spaces and . _ ( ) -, "
    "and at least one that is not a dot or a space."
)

_NAME_RE = re.compile(r'[A-Za-z0-9 ._()-]{1,63}', re.ASCII)
_OUTSIDE_RE = re.compile(r'[^A-Za-z0-9 ._()-]')
_SPACES_RE = re.compile(r' +')


def _tidy(text):
    """Trim leading and trailing spaces and collapse each run of spaces to one."""
    return _SPACES_RE.sub(' ', text.strip(' '))


def _has_real_character(text):
    return any(char not in '. ' for char in text)


def clean_worker_name(value):
    """Return the cleaned name, or ``None`` when ``value`` breaks the rule.

    Anything that is not a ``str`` (a number, a list, ``None``) is refused.
    """
    if not isinstance(value, str):
        return None
    cleaned = _tidy(value)
    if _NAME_RE.fullmatch(cleaned) is None or not _has_real_character(cleaned):
        return None
    return cleaned


def name_key(name):
    """Return the case-insensitive comparison key of a cleaned name."""
    return name.casefold()


def name_from_hostname(hostname):
    """Return a name made from an already cleaned hostname (WM-NM-4).

    Characters outside the rule become ``-``, then the trimming and
    collapsing, cut to 63; ``worker`` when nothing but dots and spaces is
    left.
    """
    text = _tidy(_OUTSIDE_RE.sub('-', hostname if isinstance(hostname, str) else ''))
    text = text[:MAX_NAME_LENGTH].rstrip(' ')
    return text if _has_real_character(text) else WORKER_NAME_FALLBACK


def suffixed_name(base, number):
    """Return ``"<base> (<number>)"``, the base cut so the whole fits 63 characters."""
    suffix = f' ({number})'
    return f'{base[:MAX_NAME_LENGTH - len(suffix)].rstrip(" ")}{suffix}'


def candidate_names(base):
    """Return ``base`` and then its suffixed forms ``(2)`` to ``(999)``, in order."""
    return [base] + [suffixed_name(base, number) for number in range(2, MAX_SUFFIX + 1)]


def pick_free_name(base, taken_keys):
    """Return the first candidate whose key is not in ``taken_keys``, else ``None``."""
    for candidate in candidate_names(base):
        if name_key(candidate) not in taken_keys:
            return candidate
    return None


def free_name(base, queryset):
    """Return the first free name for ``base`` with one ``name_key__in`` query.

    ``queryset`` is the Worker queryset to check against (the caller holds
    whatever lock it needs).  ``None`` when all 999 candidates are taken
    (the caller answers 409 "Choose another name for this worker.").
    """
    candidates = candidate_names(base)
    keys = [name_key(candidate) for candidate in candidates]
    taken = set(queryset.filter(name_key__in=keys).values_list('name_key', flat=True))
    return pick_free_name(base, taken)
