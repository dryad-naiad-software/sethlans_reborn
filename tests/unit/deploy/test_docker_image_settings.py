# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Source-tree checks for the production Docker images (#299, #300).

Skipped inside the Docker test image, which does not copy ``deploy/``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from shared.frozen_paths import get_app_dir, get_frontend_dist_dir

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCKER_DIR = REPO_ROOT / "deploy" / "docker"
DOCKERFILE = DOCKER_DIR / "manager" / "Dockerfile"

if not DOCKERFILE.is_file():
    pytest.skip("deploy/ is not copied into the Docker test image.", allow_module_level=True)


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_manager_image_builds_the_dashboard_where_the_manager_looks():
    """#299: the image builds the web dashboard and copies it to the settings' dist path."""
    build, runtime = _text(DOCKERFILE).split("FROM python:", 1)
    assert "FROM --platform=$BUILDPLATFORM node:" in build
    assert "RUN npm ci\n" in build and "RUN npm run build\n" in build
    assert "COPY --from=frontend /frontend/dist/ /app/manager/frontend/dist/\n" in runtime
    served = get_frontend_dist_dir().relative_to(get_app_dir()).as_posix()
    assert served.startswith("manager/frontend/dist/")
    assert "node" not in runtime  # no Node in the runtime image


def test_local_dashboard_build_stays_out_of_the_context():
    """#299: a developer's own dist folder never lands in the image."""
    lines = _text(REPO_ROOT / ".dockerignore").splitlines()
    assert "manager/frontend/dist/" in lines


@pytest.mark.parametrize("image", ["manager", "worker-cpu", "worker-nvidia", "worker-rocm"])
def test_production_images_ignore_user_site_packages(image):
    """#300: nothing in the runtime user's writable home joins sys.path."""
    assert "PYTHONNOUSERSITE=1" in _text(DOCKER_DIR / image / "Dockerfile")


@pytest.mark.parametrize("image", ["manager", "worker"])
def test_image_caddyfiles_are_caddy_formatted(image):
    """#300: ``caddy fmt`` indents with tabs; space indents made Caddy warn at every start."""
    lines = _text(DOCKER_DIR / image / "Caddyfile").splitlines()
    assert not [line for line in lines if line.startswith(" ")]
