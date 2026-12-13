# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Guard for the Docker test images and the root conftest.py (#501).

The images run pytest from ``/app`` with ``pytest.ini``. Without the
repo-root ``conftest.py`` next to it, the shared fixtures and hooks are
missing and tests fail only inside the image. Read from disk; skipped
inside the test image, which does not copy ``deploy/``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

MANAGER_DOCKER = Path(__file__).resolve().parents[3] / "deploy" / "docker" / "manager"
TEST_DOCKERFILES = (MANAGER_DOCKER / "Dockerfile.test", MANAGER_DOCKER / "Dockerfile.e2e")


@pytest.mark.parametrize("dockerfile", TEST_DOCKERFILES, ids=lambda p: p.name)
def test_pytest_image_copies_root_conftest_with_pytest_ini(dockerfile):
    """#501: an image that copies pytest.ini also copies the root conftest.py."""
    if not dockerfile.is_file():
        pytest.skip("deploy/ is not part of this image")
    lines = [ln.strip() for ln in dockerfile.read_text(encoding="utf-8").splitlines()]
    assert "COPY pytest.ini /app/pytest.ini" in lines
    assert "COPY conftest.py /app/conftest.py" in lines
