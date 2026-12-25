# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Source-tree checks for the production Docker images (#299, #300, #707).

Skipped inside the Docker test image, which does not copy ``deploy/``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from shared.frozen_paths import get_app_dir, get_frontend_dist_dir

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCKER_DIR = REPO_ROOT / "deploy" / "docker"
DOCKERFILE = DOCKER_DIR / "manager" / "Dockerfile"
PUBLISH_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "docker-publish.yml"
IMAGE_PREFIX = "ghcr.io/dryad-naiad-software/"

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


def _compose_images() -> list[tuple[str, str]]:
    """(compose file, image) for every Sethlans image any compose file names."""
    return [
        (path.name, service["image"])
        for path in sorted(DOCKER_DIR.glob("docker-compose*.yml"))
        for service in yaml.safe_load(_text(path))["services"].values()
        if service.get("image", "").startswith(IMAGE_PREFIX)
    ]


def _images_master_publishes_as_edge() -> set[str]:
    """The images docker-publish.yml pushes with the tag ``edge`` from master."""
    workflow = yaml.safe_load(_text(PUBLISH_WORKFLOW))
    assert "master" in workflow[True]["push"]["branches"]  # YAML 1.1 reads the key "on" as True
    assert workflow["env"]["IMAGE_PREFIX"] + "/" == IMAGE_PREFIX
    published = set()
    for job in workflow["jobs"].values():
        steps = {step.get("uses", "").split("@")[0]: step.get("with", {}) for step in job["steps"]}
        meta, build = steps["docker/metadata-action"], steps["docker/build-push-action"]
        pushes = build["push"] == "${{ github.event_name != 'pull_request' }}"
        if pushes and "type=edge,branch=master" in meta["tags"].split():
            published.add(meta["images"].replace("${{ env.IMAGE_PREFIX }}/", IMAGE_PREFIX))
    return published


def test_compose_files_default_to_a_tag_master_publishes():
    """#707: they asked for ``latest``, which only a version tag publishes, so every pull failed."""
    images = _compose_images()
    assert {name for name, _ in images} >= {
        "docker-compose.yml", "docker-compose.gpu-nvidia.yml", "docker-compose.gpu-rocm.yml",
    }
    published = _images_master_publishes_as_edge()
    for name, image in images:
        repository, _, tag = image.partition(":")
        assert tag == "${SETHLANS_IMAGE_TAG:-edge}", f"{name}: {image}"
        assert repository in published, f"{name}: {image}"
    assert re.search(r"^# SETHLANS_IMAGE_TAG=edge$", _text(DOCKER_DIR / ".env.example"), re.M)
