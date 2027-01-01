# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A user-friendly script to run the Sethlans Reborn Worker Agent.

This script ensures the worker package is importable and then launches
the agent's main loop. It provides a simple, one-command entry point.
"""
import sys
from pathlib import Path

# Reserved first argument (Unreal foundation FR-UE-27): a frozen worker runs
# the known-folder probe as a child of itself. It is handled before any
# other import or startup work and never reaches the agent.
KNOWN_FOLDER_PROBE_ARG = '--sethlans-known-folder-probe'


def _run_known_folder_probe_if_requested(argv) -> None:
    if len(argv) > 1 and argv[1] == KNOWN_FOLDER_PROBE_ARG:
        from sethlans_worker_agent.unreal_executor import known_folder_probe
        sys.exit(known_folder_probe.main())


# Reserved first argument (UL-CARD-2): a frozen worker asks Vulkan for its list
# of graphics devices in a child of itself, because a driver can crash or hang
# the program that loads it. Standard library only.
VULKAN_MAP_ARG = '--sethlans-vulkan-map'


def _run_vulkan_map_if_requested(argv) -> None:
    if len(argv) > 1 and argv[1] == VULKAN_MAP_ARG:
        from sethlans_worker_agent.cards import vulkan_map_child
        vulkan_map_child.main()  # ends the process


# Reserved first argument (issue #233): the Windows installer runs the
# bundled worker with it to list the supported Unreal editors it should
# add firewall rules for. Read-only; never starts the agent or reads config.
LIST_UNREAL_EDITORS_ARG = '--list-unreal-editors'


def _run_list_unreal_editors_if_requested(argv) -> None:
    if len(argv) > 1 and argv[1] == LIST_UNREAL_EDITORS_ARG:
        from sethlans_worker_agent import unreal_editor_list
        sys.exit(unreal_editor_list.main(list(argv[2:])))


# Reserved first arguments (setup-rebuild FR-WK-1): the one-shot setup
# commands setup mode runs. JSON on stdin and stdout; they never start the
# agent loop, Waitress or Caddy.
SETUP_COMMANDS = ('--setup-cards', '--setup-discover', '--setup-apply')


def _run_setup_command_if_requested(argv) -> None:
    if len(argv) > 1 and argv[1] in SETUP_COMMANDS:
        from sethlans_worker_agent import setup_cli
        sys.exit(setup_cli.main(list(argv[1:])))


# Reserved first argument (#640, macOS): the worker runs a guard as a child of
# itself that ends the worker's children once the worker is gone
# (child_guard). Standard library, psutil and two shared modules only.
CHILD_GUARD_ARG = '--child-guard'


def _run_child_guard_if_requested(argv) -> None:
    if len(argv) > 1 and argv[1] == CHILD_GUARD_ARG:
        from sethlans_worker_agent import child_guard_main
        sys.exit(child_guard_main.main())


# In frozen mode PyInstaller handles sys.path; only add the worker
# directory and project root when running from source.
if not getattr(sys, 'frozen', False):
    worker_dir = str(Path(__file__).resolve().parent)
    if worker_dir not in sys.path:
        sys.path.insert(0, worker_dir)
    # Ensure shared/ is importable (project root = parent of worker/).
    project_root = str(Path(__file__).resolve().parent.parent)
    if project_root not in sys.path:
        sys.path.insert(0, project_root)

if __name__ == "__main__":
    _run_child_guard_if_requested(sys.argv)  # #640: before anything else the worker does at its start
    # The probes and --list-unreal-editors first: the elevated installer runs the latter to write
    # into the install folder, which must stay owned by Administrators (#381 security review).
    _run_known_folder_probe_if_requested(sys.argv)
    _run_vulkan_map_if_requested(sys.argv)
    _run_list_unreal_editors_if_requested(sys.argv)
    from shared.default_owner import use_token_user_as_default_owner
    use_token_user_as_default_owner()  # #381: before the worker creates anything or starts a program
    _run_setup_command_if_requested(sys.argv)
    from sethlans_worker_agent import start_failure
    from shared import launcher_watch
    try:
        from sethlans_worker_agent import data_folder_check
        data_folder_check.require_data_folder()  # #928: before the agent makes its folders; exit 13
        from sethlans_worker_agent.agent import main
        main()
    except Exception as exc:  # noqa: BLE001 - #489: the traceback, then the reason as the LAST stderr line
        import traceback
        traceback.print_exc()
        start_failure.report(f"The worker stopped: {type(exc).__name__}.")
        sys.exit(1)
    finally:
        launcher_watch.finish()  # #610: with the launcher gone, nothing stays running below
