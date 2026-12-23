# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which claim each job write of this process speaks for (issue #224).

The claim answer carries the manager's ``claim_generation``; every later
write for that job sends it back, and the manager refuses one that names an
earlier claim.

One entry per job id.  **Correctness depends on the job selection never
claiming an id whose earlier run has not finished** (``job_selection``, the
same-id guard): two live runs would share the entry and the old one would send
the new claim's number.  If that guard is ever relaxed, the number must move
into ``job_data``.  The entry is dropped when the run's claim is released
(``job_resources``).
"""

from typing import Dict, Optional

from shared.claim_header import CLAIM_GENERATION_HEADER

_claims: Dict[int, int] = {}


def record(job_id, response) -> None:
    """Keep the ``claim_generation`` of a 200 claim answer for ``job_id``."""
    try:
        value = response.json().get('claim_generation')
    except (ValueError, AttributeError):
        value = None
    if isinstance(value, int) and not isinstance(value, bool):
        _claims[int(job_id)] = value
    else:
        _claims.pop(int(job_id), None)


def header(job_id) -> Dict[str, str]:
    """The header a write for ``job_id`` sends (empty when no claim is known)."""
    value = _claims.get(int(job_id))
    return {} if value is None else {CLAIM_GENERATION_HEADER: str(value)}


def current(job_id) -> Optional[int]:
    """The number kept for ``job_id``, or ``None``."""
    return _claims.get(int(job_id)) if job_id is not None else None


def forget(job_id, value: Optional[int]) -> None:
    """Drop the entry of ``job_id`` if it still holds ``value``.

    Once a run's id leaves the unfinished set, the poll thread may claim the
    job again at once; the new claim's number differs and is kept.
    """
    if value is not None and _claims.get(int(job_id)) == value:
        _claims.pop(int(job_id), None)


def clear() -> None:
    """Forget every claim (tests)."""
    _claims.clear()
