# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What differs between the operating systems Unreal renders on (#749).

One frozen ``SystemRecord`` per system holds the paths, names, switches and
texts; the modules read ``current()`` at call time instead of keeping their
own constants. A system without a record cannot render Unreal: ``find()``
gives ``None`` and the start-up check refuses it by name.

A question about the operating system itself ("is there a ``GetDriveTypeW``?")
stays in its module; a question the table can answer is never asked of
``sys.platform``. ``posix`` in a field name means every POSIX system, not Linux.

Sources, UE 5.8.4: per-user folders ``WindowsPlatformProcess.cpp`` and
``UnixPlatformProcess.cpp:263-400``; engine user folders ``Paths.cpp:204-226``;
Zen ``ZenServerInterface.cpp:162-176, 254, 447``, its server table
``ZenServerState.cpp:267``; program names: the files in ``Engine/Binaries``; switches
``UnixCommonStartup.cpp:202`` (``nocore``), ``LinuxDynamicRHI.cpp:28, 48``
(``sm6``, ``vulkan``), ``VulkanLinuxPlatform.cpp:166``
(``UseGlobalVulkanLoader``); the settings section
``LinuxPlatformProperties.h:35``, its default ``BaseEngine.ini:3429-3430``;
``-LogCmds=`` is one item without quotes: Unreal's Unix start puts them around
the value of an item with a space (``UnixCommonStartup.cpp:263-283``).
"""
import ntpath
import posixpath
import re
import sys
from dataclasses import dataclass
from types import ModuleType
from typing import Callable, Dict, Optional, Pattern, Tuple

from sethlans_worker_agent import unreal_system
from sethlans_worker_agent.unreal_executor import winpath
from sethlans_worker_agent.unreal_executor.windows_values.log_lines import LOG_CATEGORIES

Parts = Tuple[str, ...]            # a path below a known folder, one item per component
IniEntry = Tuple[str, str, str]    # (section, key, value); a key may start with '+' (add to an array)

ENGINE_USER_VERSION = '5.8'        # the engine series in UE's per-user folder names


class UnknownSystemError(RuntimeError):
    """Unreal work was asked for on a system without a record."""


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
    engine_settings: Tuple[IniEntry, ...] = ()    # in the one -ini:Engine: token of every start
    needs_windows_values: bool = False     # Unreal does not read a project's Windows settings here (``project_check``)

    # -- while a start runs --
    warmup_max_fps: Optional[int] = None   # the warm-up's frame rate limit (``warmup_frame_limit``); None: none is set
    kernel_log: Tuple[str, ...] = ()       # the command that prints what the graphics drivers reported (``kernel_log``)

    # -- the start-up check --
    refuses_root: bool = False

    # -- the worker's own page --
    page_notes: bool = False               # it says why Unreal is off here, and what else to know (``page_notes``)


# --- Windows ---------------------------------------------------------------------------------

_WIN_LOCAL = ('Profile', 'AppData', 'Local')
_WIN_SAVED = _WIN_LOCAL + ('UnrealEngine', ENGINE_USER_VERSION, 'Saved')


def _windows_isolation(profile: str) -> Dict[str, str]:
    user_profile = winpath.join(profile, 'Profile')
    drive, rest = winpath.module_for(profile).splitdrive(user_profile)
    temp = winpath.join(profile, 'Temp')
    return {
        'USERPROFILE': user_profile,
        'LOCALAPPDATA': winpath.join(profile, *_WIN_LOCAL),
        'APPDATA': winpath.join(profile, 'Profile', 'AppData', 'Roaming'),
        'HOMEDRIVE': drive,
        'HOMEPATH': rest,
        'TEMP': temp,
        'TMP': temp,
    }


WINDOWS = SystemRecord(
    name=unreal_system.WINDOWS,
    label='Windows',
    paths=ntpath,
    absolute_path=re.compile(r'[A-Za-z]:\\[^/]*', re.ASCII),
    cache_path=re.compile(r'[A-Za-z]:\\[A-Za-z0-9_.\-\\]*', re.ASCII),
    engine_path_separator=';',
    editor=('Engine', 'Binaries', 'Win64', 'UnrealEditor-Cmd.exe'),
    engine_programs=(),
    launcher_engines=True,
    posix_rights=False,
    engine_zen=('Engine', 'Binaries', 'Win64', 'zenserver.exe'),
    profile_zen=_WIN_LOCAL + ('UnrealEngine', 'Common', 'Zen', 'Install', 'zenserver.exe'),
    editor_images=('UnrealEditor-Cmd.exe', 'UnrealEditor.exe'),
    shader_worker_image='ShaderCompileWorker.exe',
    crash_reporter_prefix='CrashReportClient',
    zen_image='zenserver.exe',
    zen_server_table=None,                 # not a file there
    profile_folders=(_WIN_LOCAL, ('Profile', 'AppData', 'Roaming'), ('Profile', 'AppData', 'LocalLow'),
                     ('Profile', 'Documents'), ('Temp',)),
    profile_files=(),
    config_layers=(_WIN_SAVED + ('Config',), _WIN_LOCAL + ('Unreal Engine', 'Engine', 'Config'),
                   ('Profile', 'Documents', 'Unreal Engine', 'Engine', 'Config')),
    log_folders=(_WIN_SAVED + ('Logs',), _WIN_SAVED + ('crash-reports',)),
    csv_folder=_WIN_SAVED + ('Profiling', 'CSV'),
    temp_folder=('Temp',),
    # Scripts that every editor start runs (init_unreal.py, PythonScriptPlugin.cpp:1267), in the farm's Documents; what
    # the user's Python and pip read when Unreal installs a plugin's Python packages (PipInstall.cpp).
    left_behind=(('Profile', 'Documents', 'UnrealEngine', 'Python'), ('Profile', 'AppData', 'Roaming', 'Python'),
                 ('Profile', 'AppData', 'Roaming', 'pip'), ('Profile', 'pip')),
    startup_sections=re.compile(r'startup(_windows)?', re.ASCII),
    known_folders=(('local_appdata', _WIN_LOCAL, 'Local AppData'),
                   ('roaming_appdata', ('Profile', 'AppData', 'Roaming'), 'Roaming AppData'),
                   ('documents', ('Profile', 'Documents'), 'Documents'),
                   ('temp', ('Temp',), 'the temp folder')),
    redirected_reason=("Windows shell folders are redirected ({folder} resolves to {path}); farm Unreal "
                       "launches cannot be isolated. Use a dedicated render account."),
    not_checked_reason="the Windows known-folder check has not run yet; farm Unreal launches cannot be isolated",
    isolation=_windows_isolation,
    clean_environment=False,
    passed_variables=None,
    card_flags=('-dx12',),
)

# --- Linux -----------------------------------------------------------------------------------

_LINUX_CONFIG = ('home', '.config')
_LINUX_EPIC = _LINUX_CONFIG + ('Epic',)
_LINUX_SAVED = _LINUX_EPIC + ('UnrealEngine', ENGINE_USER_VERSION, 'Saved')
_LINUX_BINARIES = ('Engine', 'Binaries', 'Linux')
_LINUX_FOLDER_VARIABLES = (
    ('HOME', ('home',)),
    ('XDG_CONFIG_HOME', _LINUX_CONFIG),
    ('XDG_DATA_HOME', ('home', '.local', 'share')),
    ('XDG_STATE_HOME', ('home', '.local', 'state')),
    ('XDG_CACHE_HOME', ('home', '.cache')),
    ('XDG_RUNTIME_DIR', ('run',)),
    ('TMPDIR', ('tmp',)),
)
LINUX_TARGET_SETTINGS = '/Script/LinuxTargetPlatform.LinuxTargetSettings'


# What the worker reads from the log of a start that opens a card: its device, then what the render ran with.
_LINUX_LOG = f'-LogCmds=LogVulkanRHI Log, {LOG_CATEGORIES}'


def _linux_isolation(profile: str) -> Dict[str, str]:
    env = {name: posixpath.join(profile, *parts) for name, parts in _LINUX_FOLDER_VARIABLES}
    env['NODEVICE_SELECT'] = '1'  # the Mesa layer that reorders the graphics cards stays off
    return env


LINUX = SystemRecord(
    name=unreal_system.LINUX,
    label='Linux',
    paths=posixpath,
    absolute_path=re.compile(r'/(?:[^/\\]+/)*[^/\\]*', re.ASCII),
    cache_path=re.compile(r'/[A-Za-z0-9_.\-/]+', re.ASCII),
    engine_path_separator=':',
    editor=_LINUX_BINARIES + ('UnrealEditor-Cmd',),
    engine_programs=(_LINUX_BINARIES + ('UnrealEditor-Cmd',), _LINUX_BINARIES + ('ShaderCompileWorker',),
                     _LINUX_BINARIES + ('zenserver',)),
    launcher_engines=False,
    posix_rights=True,
    engine_zen=_LINUX_BINARIES + ('zenserver',),
    profile_zen=_LINUX_EPIC + ('UnrealEngine', 'Common', 'Zen', 'Install', 'zenserver'),
    editor_images=('UnrealEditor-Cmd', 'UnrealEditor'),
    shader_worker_image='ShaderCompileWorker',
    crash_reporter_prefix='CrashReportClient',
    zen_image='zenserver',
    zen_server_table='/dev/shm/UnrealEngineZen',  # nosec B108 - only read
    profile_folders=(_LINUX_CONFIG, ('home', '.local', 'share'), ('home', '.local', 'state'), ('home', '.cache'),
                     ('home', 'Documents'), ('run',), ('tmp',)),
    # xdg-user-dir reads this file; Unreal runs that program to find its Documents folder.
    profile_files=((_LINUX_CONFIG + ('user-dirs.dirs',), 'XDG_DOCUMENTS_DIR="$HOME/Documents"\n'),),
    config_layers=(_LINUX_SAVED + ('Config',), _LINUX_EPIC + ('Unreal Engine', 'Engine', 'Config'),
                   ('home', 'Documents', 'Unreal Engine', 'Engine', 'Config')),
    log_folders=(_LINUX_SAVED + ('Logs',), _LINUX_SAVED + ('crash-reports',)),
    csv_folder=_LINUX_SAVED + ('Profiling', 'CSV'),
    temp_folder=('tmp',),
    # Vulkan layers, drivers and loader settings; Mesa, NVIDIA and ALSA settings of the user; scripts that every
    # editor start runs, and the user's Python and pip, as on Windows.
    left_behind=(('home', '.local', 'share', 'vulkan'), _LINUX_CONFIG + ('vulkan',), ('home', '.drirc'),
                 ('home', '.nv', 'nvidia-application-profile*'), ('home', '.asoundrc'),
                 _LINUX_CONFIG + ('alsa',), ('home', 'Documents', 'UnrealEngine', 'Python'),
                 ('home', '.local', 'lib', 'python*'), _LINUX_CONFIG + ('pip',), ('home', '.pip')),
    # Unreal's own name here is "Linux" on x86-64 (LinuxPlatformProperties.h:28); any but the other systems' counts,
    # so no entry is missed.
    startup_sections=re.compile(r'startup(_(?!(?:windows|mac)\Z).*)?', re.ASCII | re.DOTALL),
    known_folders=(('home', ('home',), 'the home folder'),
                   ('documents', ('home', 'Documents'), 'Documents'),
                   ('temp', ('tmp',), 'the temp folder')),
    redirected_reason=("Unreal would leave its own folders on this computer ({folder} resolves to {path}); farm "
                       "Unreal launches cannot be isolated."),
    not_checked_reason="the check of Unreal's own folders has not run yet; farm Unreal launches cannot be isolated",
    isolation=_linux_isolation,
    clean_environment=True,
    passed_variables=re.compile(r'LANG|LC_[A-Z]+|TZ|USER|LOGNAME', re.ASCII),
    start_flags=('-nocore',),
    card_flags=('-vulkan', '-sm6', '-UseGlobalVulkanLoader', _LINUX_LOG),
    vulkan_cards=True,
    engine_settings=((LINUX_TARGET_SETTINGS, '+TargetedRHIs', 'SF_VULKAN_SM6'),),
    needs_windows_values=True,
    warmup_max_fps=30,
    # The newest entries only; what the kernel itself wrote since this start of the computer.
    kernel_log=('journalctl', '-k', '-n', '2000', '-o', 'json', '--no-pager'),
    refuses_root=True,
    page_notes=True,
)

_BY_NAME = {record.name: record for record in (WINDOWS, LINUX)}
RECORDS = {platform: _BY_NAME[name] for platform, name in unreal_system.NAMES.items()}  # by ``sys.platform``
_LABELS = {'darwin': 'macOS'}


def _platform() -> str:
    return sys.platform  # patch surface for tests


def find() -> Optional[SystemRecord]:
    """The record of the system the worker runs on, or ``None``."""
    return RECORDS.get(_platform())


def current() -> SystemRecord:
    """As ``find``, but raises ``UnknownSystemError`` without a record."""
    record = find()
    if record is None:
        raise UnknownSystemError(f"Unreal work is not available on {label()}")
    return record


def reported_name() -> str:
    """The system in the worker's report; ``''`` without a record."""
    record = find()
    return record.name if record is not None else ''


def label() -> str:
    """The running system's name for people."""
    record = find()
    return record.label if record is not None else _LABELS.get(_platform(), _platform())


def foreign_flags(record: SystemRecord) -> frozenset:
    """Switches, folded, that only another system's command line may carry."""
    own = {flag.lower() for flag in record.start_flags + record.card_flags}
    others = {flag.lower() for other in RECORDS.values() for flag in other.start_flags + other.card_flags}
    return frozenset(others - own)
