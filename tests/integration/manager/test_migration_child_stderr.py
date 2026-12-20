# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration test: a real failing migrate child is shortened and cannot deadlock (#331)."""

import pytest

from sethlans_manager.migration_runner import run_migrations_subprocess
from shared.manager_exit_codes import EXIT_FIRST_START_FAILED


def test_child_with_large_output_fails_with_a_shortened_reason(tmp_path, capsys):
    """#331: 400 KB on stdout and stderr does not deadlock; stderr holds the short reason, not the hidden text."""
    script = tmp_path / "manage.py"
    script.write_text(
        "import sys\n"
        "sys.stdout.write('p' * 400000)\n"
        "sys.stderr.write('e' * 400000 + '\\nTraceback (most recent call last):\\n  File \"x\"\\n"
        "RuntimeError: boom\\nDETAIL: HIDDEN\\n')\n"
        "sys.exit(1)\n"
    )
    with pytest.raises(SystemExit) as exc_info:
        run_migrations_subprocess(str(script))
    assert exc_info.value.code == EXIT_FIRST_START_FAILED
    err = capsys.readouterr().err
    assert "RuntimeError: boom" in err
    assert "HIDDEN" not in err
