# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The form of one system's Unreal rules; ``system_table`` holds a record per system (#749)."""
from dataclasses import dataclass
from types import ModuleType
from typing import Callable, Dict, Optional, Pattern, Tuple

Parts = Tuple[str, ...]            # a path below a known folder, one item per component
IniEntry = Tuple[str, str, str]    # (section, key, value); a key may start with '+' (add to an array)


@dataclass(frozen=True)
class SystemRecord:
    name: str                              # 'windows' | 'linux', as reported to the manager (``unreal_system``)
    label: str                             # for people

    # -- paths and names --
    paths: ModuleType                      # ntpath | posixpath: how this system writes a path
    absolute_path: Pattern                 # full match for a path on a UE command line ('.'/'..' are refused too)
    cache_path: Pattern                    # full match for the Unreal cache folder and every script in it
    engine_path_separator: str             # between the folders of ``engine_paths``
    editor: Parts                          # below the engine folder
    engine_programs: Tuple[Parts, ...]     # programs whose file rights are checked before an engine is accepted
    launcher_engines: bool                 # engines listed by the Epic launcher count too
    posix_rights: bool                     # folders are judged by the mount table, owner and mode bits
    engine_zen: Parts                      # where zenserver runs from: the engine ...
    profile_zen: Parts                     # ... or Unreal's own copy in the farm profile

    # -- running programs, by the file name of their image (``image_names``) --
    editor_images: Tuple[str, ...]
    shader_worker_image: str
    crash_reporter_prefix: str             # CrashReportClient and CrashReportClientEditor
    zen_image: str
    zen_server_table: Optional[str]        # the file in which Unreal lists the running Zen servers

    # -- the farm profile --
    profile_folders: Tuple[Parts, ...]     # made owner-only before each start
    profile_files: Tuple[Tuple[Parts, str], ...]  # and these files, with this text
    config_layers: Tuple[Parts, Parts, Parts]     # engine-saved, then the two user layers
    log_folders: Tuple[Parts, ...]         # trimmed by the housekeeping
    csv_folder: Parts
    temp_folder: Parts
    left_behind: Tuple[Parts, ...]         # removed before each start; the last component may hold '*'
    startup_sections: Pattern              # sections of the engine's ConsoleVariables.ini, folded to lower case
    known_folders: Tuple[Tuple[str, Parts, str], ...]  # (probe key, expected folder, name for people)
    redirected_reason: str                 # {folder} and {path}
    not_checked_reason: str

    # -- the environment --
    isolation: Callable[[str], Dict[str, str]]    # the profile's variables
    clean_environment: bool                # built from nothing (else: the worker's, with a list removed)
    passed_variables: Optional[Pattern]    # with clean_environment: the worker's variables that are passed on

    # -- the command line --
    start_flags: Tuple[str, ...] = ()      # every start
    card_flags: Tuple[str, ...] = ()       # every start that opens a card, before -graphicsadapter=N
    vulkan_cards: bool = False             # N is the card's place in Vulkan's list, not its DXGI index
    tested_makes: Optional[Tuple[str, ...]] = None  # the makes (``cards.brand``) Unreal work is taken on; None: every one
    open_makes_variable: str = ''          # set to 1 it opens the others too, for a test of one (``tested_makes``)
    engine_settings: Tuple[IniEntry, ...] = ()    # in the one -ini:Engine: token of every start
    needs_windows_values: bool = False     # Unreal does not read a project's Windows settings here (``project_check``)

    # -- while a start runs --
    warmup_max_fps: Optional[int] = None   # the warm-up's frame rate limit (``warmup_frame_limit``); None: none is set
    kernel_log: Tuple[str, ...] = ()       # the command that prints what the graphics drivers reported (``kernel_log``)

    # -- the start-up check --
    refuses_root: bool = False

    # -- the worker's own page --
    page_notes: bool = False               # it says why Unreal is off here, and what else to know (``page_notes``)
