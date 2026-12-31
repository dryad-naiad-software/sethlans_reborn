# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Static checks: the worker bundle and the worker images ship the repo-root ``VERSION`` file.

Without it ``shared.version.get_version()`` cannot answer, so the worker could not report its version
in the heartbeat (FR-VC-2, issue #539).
"""
from __future__ import annotations

import pytest

from .conftest import REPO_ROOT, SPEC_DIR

DOCKER_DIR = REPO_ROOT / "deploy" / "docker"


def test_worker_spec_bundles_version_and_fails_when_missing():
    """#539: worker.spec copies VERSION to the bundle root and stops the build when it is missing."""
    text = (SPEC_DIR / "worker.spec").read_text(encoding="utf-8")
    assert "PROJECT_ROOT / 'VERSION'" in text
    assert "(str(_VERSION_SRC), '.')" in text
    assert "VERSION file not found" in text


@pytest.mark.parametrize("flavour", ["cpu", "nvidia", "rocm"])
def test_worker_dockerfile_copies_version(flavour):
    """#539: each worker image copies VERSION to /app/VERSION, beside run_worker.py."""
    if not DOCKER_DIR.is_dir():
        pytest.skip("deploy/ is not in the Docker test image (#446)")
    text = (DOCKER_DIR / f"worker-{flavour}" / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY VERSION /app/VERSION" in text


@pytest.mark.parametrize("flavour", ["cpu", "nvidia", "rocm"])
def test_the_worker_page_files_are_in_the_bundle_and_the_images(flavour):
    """#884: worker.spec takes the whole static folder (scripts, styles, fonts); the images take all of worker/."""
    assert "'sethlans_worker_agent/web_ui/static'" in (SPEC_DIR / "worker.spec").read_text(encoding="utf-8")
    if not DOCKER_DIR.is_dir():
        pytest.skip("deploy/ is not in the Docker test image (#446)")
    assert "COPY worker/ /app/" in (DOCKER_DIR / f"worker-{flavour}" / "Dockerfile").read_text(encoding="utf-8")
