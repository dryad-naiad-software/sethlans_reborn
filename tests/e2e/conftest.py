# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Session-scoped pytest fixtures for E2E tests.

Provides session-wide cleanup of temporary artifacts (databases,
rendered output, Blender installs). The Blender builds kept across
classes and sessions are in ``tests.e2e.blender_cache`` (#388), which the
render harnesses call directly from ``setup_class``.

HTTPS clients verify the manager's self-signed certificate via
``tests.e2e.tls_trust`` rather than disabling verification.
"""

import logging
import platform
import shutil
import tempfile
from pathlib import Path

import pytest

logger = logging.getLogger(__name__)


@pytest.fixture(scope="session")
def e2e_temp_root():
    """
    Session-scoped temp root for all E2E test class temp directories.

    Cleaned up after the full suite completes.

    Yields:
        pathlib.Path: Root temp directory for this pytest session.
    """
    root = Path(tempfile.mkdtemp(prefix="sethlans_e2e_"))
    logger.info("E2E session temp root: %s", root)
    yield root
    # Clean up the session temp directory after all tests.
    try:
        if platform.system() == "Windows":
            # Windows may hold file locks; retry with on_error handler.
            def _remove_readonly(func, path, _exc_info):
                import os
                import stat
                os.chmod(path, stat.S_IWRITE)
                func(path)
            shutil.rmtree(root, onerror=_remove_readonly)
        else:
            shutil.rmtree(root)
        logger.info("Cleaned up E2E session temp root: %s", root)
    except Exception as exc:
        logger.warning(
            "Failed to clean up E2E temp root %s: %s", root, exc
        )
