# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One hostname cleaner for every hostname the worker sends and for the
manager's ``auto_enroll`` (worker management WM-NM-2).

The manager accepts a hostname that fully matches ``[A-Za-z0-9._-]{1,253}``
(``HOSTNAME_RE`` in ``manager/workers/serializers_enrollment.py``). A computer
named with spaces or non-ASCII letters would otherwise be refused, so the
name is cleaned before it is sent.
"""

import re

MAX_HOSTNAME_LENGTH = 253
HOSTNAME_FALLBACK = 'worker'

_OUTSIDE_RE = re.compile(r'[^A-Za-z0-9._-]')


def clean_hostname(raw: str) -> str:
    """Return ``raw`` with each character outside ``[A-Za-z0-9._-]`` replaced by ``-``.

    The result is cut to 253 characters; an empty (or non-text) input gives ``worker``.
    """
    if not isinstance(raw, str):
        return HOSTNAME_FALLBACK
    cleaned = _OUTSIDE_RE.sub('-', raw)[:MAX_HOSTNAME_LENGTH]
    return cleaned or HOSTNAME_FALLBACK
