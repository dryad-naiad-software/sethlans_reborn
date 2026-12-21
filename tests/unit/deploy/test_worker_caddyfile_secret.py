# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker images' static Caddyfile sets the page's per-start secret (issue #561).

Reads the file on disk; skipped inside the Docker test image, which does not copy ``deploy/``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

CADDYFILE = Path(__file__).resolve().parents[3] / "deploy" / "docker" / "worker" / "Caddyfile"
LINE = 'header_up X-Sethlans-Proxy-Secret "{env.SETHLANS_PROXY_SECRET}"'


@pytest.mark.skipif(not CADDYFILE.is_file(), reason="deploy/ is not in this image")
def test_the_public_vhost_replaces_the_secret_header_and_the_loopback_vhost_does_not():
    """#561: ``header_up`` replaces a client's own copy; one line, in the public vhost only."""
    text = CADDYFILE.read_text(encoding="utf-8")

    assert text.count(LINE) == 1
    assert text.index(LINE) < text.index("# Loopback plaintext vhost")
