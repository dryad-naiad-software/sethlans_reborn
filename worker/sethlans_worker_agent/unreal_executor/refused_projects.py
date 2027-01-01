# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What this worker refuses, all but ``SYSTEM`` until it restarts: the one record for every reason.

* ``ADAPTER``: a launch of the project reported another graphics card
  (``adapter_log``). Its key is ``project_key``.
* ``ARCHIVE``, ``OVERLAY``: the project's file on the share did not have its
  pinned checksum (``pin_mismatch``, UL-SH-7). The key is ``file_key``, the
  path and the checksum together: every project with the same wrong file is
  refused, and one that has the same checksum at the right path is not.
* ``CARD_FAULT``, ``CARD_HANG``: starts of the project ended on a fault of the
  graphics card, or one never went on after it (``not_offered``, #783). The key
  is ``project_key``. A job that only lists the shots opens no card and is not
  declined for it.
* ``SYSTEM``: this system cannot render the project as Windows does
  (``project_check``, #755). The key is ``project_key``. A job that only lists
  the shots is not declined for it: ``project_check`` looks at less for that one.

``refuse`` records one; ``refusal(params)`` gives the reason a job is declined
for (the reserver, and the job run before it does anything), or ``''``.
``asset_ids()`` are the assets known to be refused, for the report to the
manager; an asset is known once a job of it was refused or declined here.
That report holds ``MAX_REFUSED_ASSETS``. Every uploaded version of a project
counts, so when it is full the oldest ``SYSTEM`` refusals are forgotten: the next
job of such a project is checked and refused again before any start. The other
reasons are never forgotten, because only a start or a copy finds them.
``_lock`` is a leaf.
"""
import threading
from typing import Dict, Optional, Set, Tuple

from shared.unreal.worker_report import MAX_REFUSED_ASSETS

ADAPTER, ARCHIVE, OVERLAY, SYSTEM = 'adapter', 'archive', 'overlay', 'system'
CARD_FAULT, CARD_HANG = 'card_fault', 'card_hang'
_WRONG_FILE = "its {what} on the share did not have the pinned checksum on this worker (refused until restart)."
REASONS = {
    ADAPTER: "its project reported another graphics card on this worker (refused until restart).",
    ARCHIVE: _WRONG_FILE.format(what='archive'),
    OVERLAY: _WRONG_FILE.format(what='overlay'),
    SYSTEM: "its project cannot be rendered as on Windows on this worker (the worker log names the cause).",
    CARD_FAULT: "its project made the graphics card stop answering three times in a row on this worker "
                "(refused until restart).",
    CARD_HANG: "its project hung on this worker because the graphics card stopped answering (refused until restart).",
}

_lock = threading.Lock()
_refused: Dict[Tuple[str, str], Set[int]] = {}  # (reason, key) -> the asset ids seen with it


def project_key(params) -> str:
    """What ran: ``<archive sha256>:<overlay sha256 or ''>`` (an overlay replaces ``Config/**``, so another
    overlay on the same archive is another project here, and cannot get the archive's owner refused)."""
    return f"{params.archive_sha256}:{params.overlay_sha256 or ''}"


def file_key(reason: str, params) -> str:
    """The key of the job's archive or overlay: ``<path in the share>:<sha256>``."""
    if reason == ARCHIVE:
        return f"{params.archive_path}:{params.archive_sha256}"
    return f"{params.overlay_path}:{params.overlay_sha256}"


def _add_asset(found: Tuple[str, str], asset_id: Optional[int]) -> None:
    """Note the asset of a refusal and keep the report from getting too long. Under ``_lock``."""
    _refused[found].update({asset_id} - {None})
    for key in [key for key, ids in _refused.items() if key[0] == SYSTEM and ids]:   # the oldest first
        if len(set().union(*_refused.values())) <= MAX_REFUSED_ASSETS:
            return
        del _refused[key]


def refuse(reason: str, key: str, asset_id: Optional[int] = None) -> bool:
    """Record it; true when it was not refused for this reason before."""
    with _lock:
        new = (reason, key) not in _refused
        _refused.setdefault((reason, key), set())
        _add_asset((reason, key), asset_id)
        return new


def count(reason: str) -> int:
    """How many different checksums (``ARCHIVE``, ``OVERLAY``) or projects (every other reason) are refused for it."""
    with _lock:
        keys = [key for refused_for, key in _refused if refused_for == reason]
    return len(set(keys if reason not in (ARCHIVE, OVERLAY) else (key.rpartition(':')[2] for key in keys)))


def refusal(params) -> str:
    """Why a job with these ``JobParams`` is declined on this worker, or ``''``."""
    keys = [(ADAPTER, project_key(params)), (ARCHIVE, file_key(ARCHIVE, params))]
    if not params.is_shots:
        keys += [(reason, project_key(params)) for reason in (SYSTEM, CARD_FAULT, CARD_HANG)]
    if params.overlay_sha256:
        keys.append((OVERLAY, file_key(OVERLAY, params)))
    with _lock:
        for found in keys:
            if found in _refused:
                _add_asset(found, params.asset_id)
                return REASONS[found[0]]
    return ''


def refused_for_card(project: str) -> bool:
    """Whether ``project`` (``project_key``) is refused because of a graphics card that stopped answering."""
    with _lock:
        return any((reason, project) in _refused for reason in (CARD_FAULT, CARD_HANG))


def asset_ids() -> Tuple[int, ...]:
    """The ids of the assets this worker refuses, sorted."""
    with _lock:
        return tuple(sorted(set().union(*_refused.values())))


def reset_for_tests() -> None:
    with _lock:
        _refused.clear()
