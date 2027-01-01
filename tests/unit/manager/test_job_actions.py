# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests: which job statuses may be requeued (AC-1, AC-2, AC-3) and which
may be canceled. The fields a requeue resets and the refused upload of a
canceled job are integration tests.
"""

from workers.models.jobs import JobStatus
from workers.serializers.jobs import VALID_STATUS_TRANSITIONS


class TestRequeueStatusTransitions:
    """AC-1, AC-2, AC-3: Which statuses allow requeue (→ QUEUED)."""

    def test_error_allows_requeue(self):
        """AC-1: ERROR → QUEUED is a valid transition."""
        allowed = VALID_STATUS_TRANSITIONS.get(JobStatus.ERROR, [])
        assert JobStatus.QUEUED in allowed

    def test_canceled_allows_requeue(self):
        """AC-2: CANCELED → QUEUED is a valid transition."""
        allowed = VALID_STATUS_TRANSITIONS.get(JobStatus.CANCELED, [])
        assert JobStatus.QUEUED in allowed

    def test_queued_does_not_allow_requeue(self):
        """AC-3: QUEUED → QUEUED is NOT valid."""
        allowed = VALID_STATUS_TRANSITIONS.get(JobStatus.QUEUED, [])
        assert JobStatus.QUEUED not in allowed

    def test_rendering_does_not_allow_requeue(self):
        """AC-3: RENDERING → QUEUED is NOT valid."""
        allowed = VALID_STATUS_TRANSITIONS.get(JobStatus.RENDERING, [])
        assert JobStatus.QUEUED not in allowed

    def test_done_does_not_allow_requeue(self):
        """AC-3: DONE → QUEUED is NOT valid."""
        allowed = VALID_STATUS_TRANSITIONS.get(JobStatus.DONE, [])
        assert JobStatus.QUEUED not in allowed


class TestCancelStatusTransitions:
    """Cancel → CANCELED transition rules for the cancel action."""

    def test_queued_allows_cancel(self):
        """QUEUED → CANCELED is valid."""
        allowed = VALID_STATUS_TRANSITIONS.get(JobStatus.QUEUED, [])
        assert JobStatus.CANCELED in allowed

    def test_rendering_allows_cancel(self):
        """RENDERING → CANCELED is valid."""
        allowed = VALID_STATUS_TRANSITIONS.get(JobStatus.RENDERING, [])
        assert JobStatus.CANCELED in allowed

    def test_done_does_not_allow_cancel(self):
        """DONE → CANCELED is NOT valid."""
        allowed = VALID_STATUS_TRANSITIONS.get(JobStatus.DONE, [])
        assert JobStatus.CANCELED not in allowed

    def test_error_does_not_allow_cancel(self):
        """ERROR → CANCELED is NOT valid."""
        allowed = VALID_STATUS_TRANSITIONS.get(JobStatus.ERROR, [])
        assert JobStatus.CANCELED not in allowed

    def test_canceled_does_not_allow_cancel(self):
        """CANCELED → CANCELED is NOT valid (already canceled)."""
        allowed = VALID_STATUS_TRANSITIONS.get(JobStatus.CANCELED, [])
        assert JobStatus.CANCELED not in allowed


class TestValidStatusTransitionsCompleteness:
    """Ensure every JobStatus has a transitions entry."""

    def test_all_statuses_have_entries(self):
        for status_val in JobStatus:
            assert status_val in VALID_STATUS_TRANSITIONS, (
                f"Missing VALID_STATUS_TRANSITIONS entry for {status_val}"
            )

    def test_done_is_terminal(self):
        """DONE has no valid outgoing transitions."""
        assert VALID_STATUS_TRANSITIONS[JobStatus.DONE] == []
