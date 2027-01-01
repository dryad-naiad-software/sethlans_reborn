# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every image with the manager passes on the notice of Swagger UI, which ``/api/docs/`` is made with."""
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
IMAGES = REPO_ROOT / "deploy" / "docker" / "manager"
NOTICE = "packaging/licenses/swagger-ui-NOTICE.txt"

if not (IMAGES / "Dockerfile").is_file():
    pytest.skip("needs the source tree; deploy/ is not copied into the Docker test image", allow_module_level=True)


@pytest.mark.parametrize("name, source, target", [
    ("Dockerfile", NOTICE, "/app/licenses/"),
    ("Dockerfile.dev", NOTICE, "/app/licenses/"),
    ("Dockerfile.test", "packaging/", "/app/packaging/"),
    ("Dockerfile.e2e", "packaging/", "/app/packaging/"),
])
def test_image_holds_the_swagger_ui_notice(name, source, target):
    """The notice is copied, by itself or with its folder."""
    assert (REPO_ROOT / NOTICE).is_file()
    copied = re.findall(r"^COPY (\S+) (\S+)$", (IMAGES / name).read_text(encoding="utf-8"), re.M)
    assert (source, target) in copied


def test_every_manager_image_is_checked():
    """A new manager image is added to the list above."""
    assert {path.name for path in IMAGES.glob("Dockerfile*") if path.suffix != ".dockerignore"} == {
        "Dockerfile", "Dockerfile.dev", "Dockerfile.test", "Dockerfile.e2e"}
