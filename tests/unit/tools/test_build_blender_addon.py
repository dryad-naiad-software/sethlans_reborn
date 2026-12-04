# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``tools/build_blender_addon.py``: the development CLI around the add-on build (BA-AD-7).

The build itself is mocked; ``tests/unit/shared/test_blender_addon_build*.py``
cover it.
"""

import pytest

from shared.blender_addon_build import AddonSourceMissing
from tools import build_blender_addon as cli


@pytest.mark.parametrize("argv, version", [([], None), (["--version", "1.2.3"], "1.2.3")])
def test_writes_the_built_zip_and_exits_0(mocker, tmp_path, capsys, argv, version):
    """BA-AD-7: the CLI writes the build's bytes to the path given, with the version passed through."""
    build = mocker.patch.object(cli, "build_addon_zip", return_value=b"PK zip bytes")
    out = tmp_path / "sethlans.zip"
    assert cli.main([str(out), *argv]) == 0
    build.assert_called_once_with(version)
    assert out.read_bytes() == b"PK zip bytes"
    assert str(out) in capsys.readouterr().out


def test_a_build_error_exits_1_and_writes_nothing(mocker, tmp_path, capsys):
    """BA-AD-7: a failed build is reported on stderr, exit 1, no output file."""
    mocker.patch.object(cli, "build_addon_zip", side_effect=AddonSourceMissing("no add-on here"))
    out = tmp_path / "sethlans.zip"
    assert cli.main([str(out)]) == 1
    assert not out.exists()
    assert "error: no add-on here" in capsys.readouterr().err
