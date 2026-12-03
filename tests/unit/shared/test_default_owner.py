# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The owner of what an elevated Sethlans process creates on Windows (#381; ``shared.default_owner``).

An elevated token's default owner is ``BUILTIN\\Administrators``; each
entry point makes it the token's user, so a folder Sethlans made is never
refused later as another account's, but only after the paths the elevated
installer runs to write into the install folder. The Win32 layer is mocked
here; the real calls run in
``tests/integration/shared/test_default_owner_integration.py``.
"""
import ast
import ctypes
from pathlib import Path

import pytest

from shared import default_owner, owner_only_acl

REPO = Path(__file__).resolve().parents[3]
USER = "S-1-5-21-1-2-3-1001"
ADMINS = owner_only_acl.ADMINISTRATORS_SID
CALL = "use_token_user_as_default_owner"
# The worker's start paths the elevated installer (or the worker itself) runs before it may change owner.
WORKER_FIRST = ("_run_known_folder_probe_if_requested", "_run_list_unreal_editors_if_requested")


@pytest.fixture
def win(mocker):
    """Windows, with the token's (user, default owner) and SetTokenInformation mocked."""
    mocker.patch.object(default_owner, "_is_windows", return_value=True)
    mocker.patch.object(default_owner, "_kept_failure", [])
    sids = mocker.patch.object(default_owner, "_sids")
    setter = mocker.patch.object(default_owner, "_set_token_owner")
    return sids, setter


def test_an_elevated_token_gets_the_user_as_default_owner(win):
    """#381: the elevated default owner (Administrators) is replaced by the token's user."""
    sids, setter = win
    sids.return_value = (USER, ADMINS)

    assert default_owner.use_token_user_as_default_owner() is True

    setter.assert_called_once_with(USER)


def test_a_token_already_owned_by_its_user_is_left_alone(win):
    """#381: an unelevated token (or the "Object creator" policy) already makes the user the owner."""
    sids, setter = win
    sids.return_value = (USER, USER)

    assert default_owner.use_token_user_as_default_owner() is False

    setter.assert_not_called()


def test_a_failure_never_raises_and_is_logged_again_once_there_is_a_log(win, caplog):
    """#381: any failure (here a ctypes argument error) is logged and the start goes on; the
    windowed launcher logs it once more after its log is set up, and only once."""
    sids, setter = win
    sids.return_value = (USER, ADMINS)
    setter.side_effect = ctypes.ArgumentError("argument 1: wrong type")

    assert default_owner.use_token_user_as_default_owner() is False
    caplog.clear()
    default_owner.log_kept_failure()
    default_owner.log_kept_failure()

    assert [record.levelname for record in caplog.records] == ["ERROR"]
    assert "wrong type" in caplog.text


def test_other_systems_change_nothing(mocker):
    """#381: off Windows there is no default owner to change."""
    mocker.patch.object(default_owner, "_is_windows", return_value=False)
    sids = mocker.patch.object(default_owner, "_sids")

    assert default_owner.use_token_user_as_default_owner() is False

    sids.assert_not_called()


@pytest.mark.parametrize("attributes, may_own", [
    (0x0000000F, True),   # mandatory, enabled by default, enabled, owner: an elevated Administrators
    (0x00000008, False),  # owner but not enabled
    (0x0000001C, False),  # owner, enabled, but deny-only (an unelevated Administrators)
    (0x00000007, False),  # enabled, not owner
], ids=["enabled-owner", "disabled", "deny-only", "not-owner"])
def test_only_enabled_owner_groups_count(attributes, may_own):
    """#381 keeping #228: only an enabled SE_GROUP_OWNER group that is not deny-only may own."""
    assert default_owner._may_own(attributes) is may_own


def _is_main_block(node) -> bool:
    return isinstance(node, ast.If) and ast.unparse(node.test) in ("__name__ == '__main__'", '__name__ == "__main__"')


def _start_calls(path: Path) -> tuple[list[str], list[str]]:
    """``(calls in the first __main__ block, every call the program makes at its start)``, in order.

    The start is the module's top-level code (functions and classes are not run at import), so
    run_manager's module-level ``dispatch_before_django`` counts as well as each ``main()``.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    blocks = [node for node in tree.body if _is_main_block(node)]
    assert blocks, f"{path} has no __main__ block"
    top = [node for node in tree.body if not isinstance(node, (ast.FunctionDef, ast.ClassDef))]

    def names(statements) -> list[str]:
        calls = sorted((n for stmt in statements for n in ast.walk(stmt) if isinstance(n, ast.Call)),
                       key=lambda n: (n.lineno, n.col_offset))
        return [getattr(n.func, "id", getattr(n.func, "attr", "")) for n in calls]

    return names(blocks[0].body), names(top)


# (what must run before the call, the first real start calls the call must come before)
ORDER = {
    "launcher/run_launcher.py": ((), ("main",)),
    # dispatch_before_django (run_manager_flags.py) runs every pre-Django flag: --read-scene, --setup,
    # --hash-password. The call is named here, not the flags, so a moved dispatch keeps the check.
    "manager/run_manager.py": ((), ("dispatch_before_django", "main")),
    "worker/run_worker.py": (WORKER_FIRST, ("_run_setup_command_if_requested", "main")),
}


@pytest.mark.parametrize("entry", sorted(ORDER))
def test_every_entry_point_sets_the_default_owner_at_start(entry):
    """#381: each program's start sets the default owner before its first real start call (the
    worker before --setup-cards, which makes the worker folder), and the worker only after the probe and
    --list-unreal-editors, which the elevated installer runs to write into the install folder."""
    in_main, start = _start_calls(REPO / entry)
    before, after = ORDER[entry]

    assert CALL in in_main
    position = start.index(CALL)
    assert all(start.index(first) < position for first in before)
    assert position < min(start.index(name) for name in after)
