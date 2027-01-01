# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Texts from a worker that persons read: failure reasons and the warnings of a sequence.

The worker masks what it sends; the manager masks it once more before it is stored, with the same rules
(``shared/log_masking.py``), and takes out the names of the accepted machines, which persons are not told.

Only a name that cannot be an ordinary word or a number is taken out: at least :data:`MIN_LENGTH` characters, with
a letter and with a digit, ``-``, ``_`` or ``.`` in it (``DESKTOP-4F7K2``, ``node-07``).  A machine called ``alpha``,
``4090`` or ``5.2.2`` stays, else "alpha channel", a card or a Blender version would lose what explains the failure.
"""

import re

from shared.log_masking import MASK, mask, readable

from ..models import Worker
from ..worker_states import accepted_q

MIN_LENGTH = 4
_NOT_A_WORD = re.compile(r'(?=.*[^\W\d_]).*[0-9._-]')


def _names():
    """The names to take out, the longest first: each accepted machine's name, its hostname and that without its domain."""
    found = set()
    for hostname, name in Worker.objects.filter(accepted_q()).order_by().values_list('hostname', 'name'):
        found.update((hostname or '', (hostname or '').split('.')[0], name or ''))
    return sorted((name for name in found if len(name) >= MIN_LENGTH and _NOT_A_WORD.match(name)),
                  key=len, reverse=True)


def for_persons(*texts):
    """Each of ``texts`` as it may be stored where a person reads it, in a list; one query, none without a text."""
    if not any(texts):
        return list(texts)
    masked = [mask(readable(text)) for text in texts]
    names = _names()
    if not names:
        return masked
    pattern = re.compile(rf"(?i)(?<![\w-])(?:{'|'.join(map(re.escape, names))})(?![\w-])")
    return [pattern.sub(MASK, text) for text in masked]
