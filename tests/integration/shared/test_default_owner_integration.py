# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``shared.default_owner`` with the real Windows token and real ACLs (#381).

A child process (so this test process's token is never changed) sets
its default owner the way each Sethlans entry point does, makes a data
folder and its ``manager`` folder with plain ``os.mkdir``, and starts a
grandchild that makes ``worker`` the same way, as setup's
``run_worker --setup-cards`` does. ``prepare_data_root`` must accept all
three, each owned by the token user.

On an unelevated session the default owner already is the user,
so this shows the real calls and the acceptance only. On an elevated
token (GitHub's Windows runners) the default owner starts as
Administrators: there it shows the change, its inheritance by the
grandchild, and the fix for #381 (without it the folders are refused).
"""
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the token default owner exists on Windows only")
REPO_ROOT = Path(__file__).resolve().parents[3]

CHILD = textwrap.dedent("""
    import json, os, subprocess, sys
    from pathlib import Path
    from shared import data_folder, default_owner, owner_only_acl_win as win
    root = Path(sys.argv[1])
    before = win.token_owner_sid()
    changed = default_owner.use_token_user_as_default_owner()
    default_owner._set_token_owner(win.token_user_sid())  # the real call, also where nothing changes
    os.mkdir(root)
    os.mkdir(root / "manager")
    subprocess.run([sys.executable, "-c", "import os, sys; os.mkdir(sys.argv[1])", str(root / "worker")], check=True)
    data_folder.prepare_data_root(root)
    owners = {name: win.read_security(str(root / name))[1] for name in ("", "manager", "worker")}
    print(json.dumps({"user": win.token_user_sid(), "before": before, "after": win.token_owner_sid(),
                      "changed": changed, "owners": owners}))
""")


def test_folders_an_entry_point_and_its_child_make_are_the_users_and_accepted(tmp_path):
    """#381: after ``use_token_user_as_default_owner`` plain mkdir in the process and in a process
    it starts gives folders owned by the token user, and ``prepare_data_root`` accepts them."""
    root = tmp_path / "Sethlans"
    done = subprocess.run([sys.executable, "-c", CHILD, str(root)], capture_output=True, text=True,
                          timeout=60, cwd=str(REPO_ROOT))

    assert done.returncode == 0, done.stderr
    report = json.loads(done.stdout.strip().splitlines()[-1])
    assert report["after"] == report["user"]
    assert report["changed"] is (report["before"] != report["user"])
    assert set(report["owners"].values()) == {report["user"]}


def test_an_elevated_token_still_lists_administrators_as_a_possible_owner():
    """#381 keeping #228: on an elevated token Administrators is an enabled owner group, so
    ``current_owner_sids`` still accepts what it owns once the default owner is the user.
    Read in this process (nothing is changed)."""
    from shared import default_owner, owner_only_acl, owner_only_acl_win as win

    if win.token_owner_sid() == win.token_user_sid():
        pytest.skip("not an elevated token whose default owner is Administrators")
    assert owner_only_acl.ADMINISTRATORS_SID in default_owner.owner_group_sids()
