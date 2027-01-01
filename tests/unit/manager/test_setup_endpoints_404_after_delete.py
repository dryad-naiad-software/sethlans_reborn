# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The modules of the deleted setup wizard stay deleted (FR-DEL3, FR-DEL4).

That no ``/api/setup/*`` path is served by the normal manager is an
integration test (``test_setup_endpoints_gone.py``).
"""

from __future__ import annotations

import pytest


def test_no_workers_urls_setup_module():
    """``workers.urls_setup`` is gone (FR-DEL3)."""
    with pytest.raises(ImportError):
        import workers.urls_setup  # noqa: F401


def test_no_setup_gate_middleware_module():
    """``sethlans_manager.middleware.setup_gate`` is gone (FR-DEL4)."""
    with pytest.raises(ImportError):
        from sethlans_manager.middleware import setup_gate  # noqa: F401
