# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Pure rules for deriving a parent's status from its children (issue #219).

A *parent* is a ``TiledJob``, an ``Animation`` or an ``AnimationFrame``.
Its children are render ``Job`` rows (tiles or frames), or, for a tiled
``Animation``, its ``AnimationFrame`` rows.  This module holds no ORM
code so the rules can be unit-tested in isolation; the DB-facing side
lives in ``parent_status.py``.

Rules
-----
* **COMPLETE** — every expected child is DONE.  The caller then assembles
  (tiled job / tiled frame) or marks the parent DONE (animation).
* **FAILED** — every child is terminal (DONE/ERROR/CANCELED) and at least
  one is not DONE.  The parent goes to ERROR with a reason.  A child that
  is still QUEUED or RENDERING keeps the parent active, so the parent never
  flips to ERROR while siblings render.  Stuck-job auto-requeue only acts
  on RENDERING children (non-terminal), so a child that may still be
  auto-requeued keeps the parent active too.  A child canceled on its
  own (``jobs/<id>/cancel/``) counts like one in ERROR.
* **Canceled** — a parent ended as a whole, by its own ``cancel/`` or the
  project's ``cancel_all_jobs/`` (#874), keeps CANCELED
  until one of its jobs waits again (``parent_canceled.py``); these rules
  are not asked before.
* **Active** — anything else.  ``RENDERING`` once any child has left
  QUEUED (or the parent was already RENDERING), else ``QUEUED``.  A parent
  in ERROR returns to an active state as soon as a failed child is
  requeued, so the retry can still complete it.
* **Deleted tile** (``tiles_deleted``, issues #642, #862): a tile parent with
  fewer tile rows than places can never be assembled.  While other tiles are
  open it stays active; after that it goes to ERROR with a fixed reason.
"""

from dataclasses import dataclass

COMPLETE = 'COMPLETE'
FAILED = 'FAILED'
QUEUED = 'QUEUED'
RENDERING = 'RENDERING'

# Cap for a single child's error text copied into the parent's reason.
CHILD_DETAIL_MAX = 500
REASON_MAX = 2000


@dataclass(frozen=True)
class ChildSummary:
    """Counts of a parent's children by status."""

    total: int = 0
    queued: int = 0
    done: int = 0
    error: int = 0
    canceled: int = 0
    render_time: int = 0

    @property
    def failed(self):
        """Children that ended without producing output."""
        return self.error + self.canceled

    @property
    def active(self):
        """Children that are not terminal (QUEUED, RENDERING, ...)."""
        return self.total - self.done - self.failed

    @property
    def started(self):
        """Children that have left QUEUED."""
        return self.total - self.queued


def next_parent_state(summary, expected, current_status):
    """Return COMPLETE, FAILED, QUEUED or RENDERING for a parent.

    Args:
        summary: ``ChildSummary`` of the parent's children.
        expected: number of children the parent needs DONE to complete.
        current_status: the parent's current status string.
    """
    if expected > 0 and summary.done >= expected:
        return COMPLETE
    if summary.total > 0 and summary.active == 0 and summary.failed > 0:
        return FAILED
    if current_status == RENDERING or summary.started > 0:
        return RENDERING
    return QUEUED


def tiles_deleted(summary, expected):
    """True for a tile parent that no tile can bring to DONE any more (issues #642, #862).

    There are fewer tile rows than ``expected`` places, so a tile was deleted,
    and none of the others is still open.
    """
    return summary.active == 0 and summary.total < expected


def _truncate(text, limit):
    text = (text or '').strip()
    if len(text) <= limit:
        return text
    return text[:limit - 3].rstrip() + '...'


def failure_reason(summary, noun, first_failure=None):
    """Build a human-readable reason for a FAILED parent.

    Args:
        summary: ``ChildSummary`` of the children.
        noun: plural child noun, e.g. ``'tiles'`` or ``'frames'``.
        first_failure: optional ``(label, message)`` of one failed child, the label in plain words (``piece_names``).

    Example:
        ``1 of 4 tiles did not complete (1 failed). First failure:
        Tile 0, 1: CUDA out of memory``
    """
    parts = []
    if summary.error:
        parts.append(f"{summary.error} failed")
    if summary.canceled:
        parts.append(f"{summary.canceled} canceled")
    reason = (
        f"{summary.failed} of {summary.total} {noun} did not complete"
        f" ({', '.join(parts)})."
    )
    if first_failure:
        label, message = first_failure
        detail = _truncate(message, CHILD_DETAIL_MAX)
        if detail:
            reason += f" First failure: {label}: {detail}"
    return _truncate(reason, REASON_MAX)


# Why a parent with deleted pieces ends in ERROR.
TILE_DELETED_JOB = "A tile of this job was deleted; create the job again."
TILE_DELETED_ANIMATION = "A tile of this animation was deleted; create the animation again."
FRAMES_DELETED = "Every frame of this animation was deleted; create the animation again."

ASSEMBLY_FAILURE_PREFIXES = ('Tile assembly failed: ', 'Frame assembly failed: ')


class AssemblyError(ValueError):
    """An assembly failure whose text we write ourselves: no path, host or user name in it."""


def assembly_failure_reason(what, error):
    """Reason stored when image assembly raises (``what``: Tile or Frame).

    The project's owner reads it (UR-OW-7), so it never quotes an exception
    we did not write: an OSError or Pillow text can hold the manager's paths,
    and with them a user or server name. The caller logs the full error.

    Args:
        what: ``'Tile'`` or ``'Frame'``.
        error: the exception, or a fixed text of our own.
    """
    if isinstance(error, (str, AssemblyError)):
        message = str(error)
    elif isinstance(error, OSError) and error.strerror:
        message = error.strerror
    else:
        message = f"Unexpected error ({type(error).__name__}); see the manager log."
    return f"{what} assembly failed: {_truncate(message, CHILD_DETAIL_MAX)}"


def is_assembly_failure(error_message):
    """True when an ERROR reason was written by a failed image assembly.

    A parent in that state has every child DONE, or a tile of it was deleted;
    it must not be claimed for assembly again by a later child refresh.
    """
    return (error_message or '').startswith(ASSEMBLY_FAILURE_PREFIXES)
