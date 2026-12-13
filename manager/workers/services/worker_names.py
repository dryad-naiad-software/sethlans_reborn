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

from shared.worker_names import (  # noqa: F401 - the rule, re-exported
    MAX_NAME_LENGTH, NAME_RULE_MESSAGE, clean_worker_name, name_from_hostname,
)

# The rule itself is in ``shared/worker_names.py``: the worker checks and cleans names with it too.
MAX_SUFFIX = 999


def name_key(name):
    """Return the case-insensitive comparison key of a cleaned name."""
    return name.casefold()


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
