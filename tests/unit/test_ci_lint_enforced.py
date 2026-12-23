# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The CI flake8 commands fail a run on a style finding (#604)."""
from pathlib import Path

import pytest

_WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


@pytest.mark.skipif(not _WORKFLOWS.is_dir(), reason="checkout without the workflow files")
@pytest.mark.parametrize("name", ["python-ci.yml", "python-ci-self-hosted.yml", "docker-test.yml"])
def test_flake8_is_enforced(name):
    """#604: no workflow may run flake8 with --exit-zero."""
    assert "--exit-zero" not in (_WORKFLOWS / name).read_text(encoding="utf-8")
