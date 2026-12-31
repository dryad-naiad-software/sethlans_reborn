# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared autouse stub for the yield-requeue unit tests: no database connection is needed."""

from contextlib import nullcontext
from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture(autouse=True)
def _no_db_transaction():
    """Replace transaction.atomic() with a no-op context manager.

    ``requeue_uncounted`` asks the connection whether it is inside an atomic block; the stand-in says yes.
    """
    in_atomic = MagicMock()
    in_atomic.in_atomic_block = True
    with patch(
        "workers.views.job_yield_actions.transaction.atomic",
        side_effect=lambda: nullcontext(),
    ), patch(
        "workers.views.stuck_jobs.transaction.get_connection", return_value=in_atomic,
    ), patch(
        "workers.views.stuck_jobs.record_exits",  # the render history (#885) needs the database
    ):
        yield
