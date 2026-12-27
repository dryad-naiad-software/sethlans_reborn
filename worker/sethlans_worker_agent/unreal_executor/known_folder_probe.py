# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Known-folder probe, run as a short child process in the FR-UE-27
isolation environment (Unreal foundation FR-UE-27, research §2, §4).

It resolves ``FOLDERID_LocalAppData``, ``FOLDERID_RoamingAppData`` and
``FOLDERID_Documents`` with ``SHGetKnownFolderPath`` and the temp path
with ``GetTempPathW``, and prints **one** JSON line::

    {"schema": 1, "folders": {"local_appdata": "...", "roaming_appdata": "...",
     "documents": "...", "temp": "..."}, "errors": {"documents": "0x80070003"}}

On Linux it resolves the home, documents and temp folders the way Unreal does
(``UnixPlatformProcess.cpp:263-400``): ``HOME``; the first line of
``xdg-user-dir DOCUMENTS``, else ``$HOME/Documents``; ``TMPDIR``, else ``/var/tmp``.

A folder whose call fails is ``null`` in ``folders`` with its HRESULT in
``errors``. The worker (``user_state.check_known_folders``) compares the
paths with the farm profile.

**Self-contained on purpose:** it imports the standard library and, on Linux,
``helper_process``, which needs nothing else either. It
runs as ``python -I <this file>`` from source (isolated mode does not put
the worker package on ``sys.path``; the start as a program adds it, last) and
through the reserved first argument ``--sethlans-known-folder-probe`` of a frozen worker, which
``run_worker.py`` handles before any other import or startup work.
"""
import json
import os
import subprocess  # nosec B404 - for its errors
import sys

SCHEMA = 1
# GUIDs from KnownFolders.h.
FOLDER_IDS = (
    ('local_appdata', '{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}'),
    ('roaming_appdata', '{3EB685DB-65F9-4CF6-A03A-E3EF65729F3D}'),
    ('documents', '{FDD39AD0-238F-46AF-ADB4-6C85480369C7}'),
)
_KF_FLAG_DEFAULT = 0
XDG_TIMEOUT_SECONDS = 5  # with the wait after the kill below the worker's limit for the whole probe
XDG_KILL_WAIT_SECONDS = 2
XDG_MAX_BYTES = 4095  # what Unreal's fgets() takes of a line (UNIX_MAX_PATH less the end mark)


def _known_folder(ctypes, shell32, ole32, guid_text):
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [('Data1', wintypes.DWORD), ('Data2', wintypes.WORD), ('Data3', wintypes.WORD),
                    ('Data4', ctypes.c_ubyte * 8)]

    guid = GUID()
    hr = ole32.CLSIDFromString(guid_text, ctypes.byref(guid))
    if hr != 0:
        return None, f"0x{hr & 0xFFFFFFFF:08X}"
    out = ctypes.c_void_p()
    hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), _KF_FLAG_DEFAULT, None, ctypes.byref(out))
    try:
        if hr != 0 or not out.value:
            return None, f"0x{hr & 0xFFFFFFFF:08X}"
        return ctypes.wstring_at(out.value), ''
    finally:
        if out.value:
            ole32.CoTaskMemFree(out)


def _temp_path(ctypes, kernel32):
    size = kernel32.GetTempPathW(0, None)
    if not size:
        return None, f"0x{ctypes.get_last_error():08X}"
    buf = ctypes.create_unicode_buffer(size + 1)
    written = kernel32.GetTempPathW(size + 1, buf)
    if not written or written > size:
        return None, f"0x{ctypes.get_last_error():08X}"
    return buf.value, ''


def documents_from(output: str, home: str) -> str:
    """Unreal's Documents folder: the first line of the program's output less its last character (the line break)."""
    first = output.partition('\n')
    line = first[0] + first[1]
    return line[:-1] if len(line) > 1 else home + '/Documents'


def _run_xdg_user_dir(env: dict) -> str:
    """The first line ``xdg-user-dir DOCUMENTS`` prints; nothing when the program is missing, as for Unreal.

    A program that is stopped, or whose own child holds the pipe, has answered when that line is complete;
    otherwise its silence is a time-out and not an empty answer.
    """
    from sethlans_worker_agent.utils import helper_process
    try:
        result = helper_process.run(['xdg-user-dir', 'DOCUMENTS'], XDG_TIMEOUT_SECONDS, env=env,
                                    max_output=XDG_MAX_BYTES, kill_wait_s=XDG_KILL_WAIT_SECONDS)
    except (FileNotFoundError, PermissionError):
        return ''
    if result.left_running:
        raise helper_process.LeftRunning
    line, line_break, _rest = result.output.partition(b'\n')
    ended = result.returncode is not None and not result.truncated
    if not (ended or line_break or len(line) == XDG_MAX_BYTES):
        raise subprocess.TimeoutExpired('xdg-user-dir', XDG_TIMEOUT_SECONDS)
    return (line + line_break).decode('utf-8', 'replace')


def probe_linux(environ, run_xdg=_run_xdg_user_dir) -> dict:
    """The folders Unreal uses on Linux with the environment ``environ``."""
    home = environ.get('HOME', '')
    if not home:
        return {'schema': SCHEMA, 'folders': {}, 'errors': {'home': 'no HOME'}}
    # A packaged worker's start-up code points the loader at its own libraries; Unreal's shell has none of that.
    env = {name: value for name, value in environ.items() if not name.startswith('LD_')}
    folders, errors = {'home': home, 'temp': environ.get('TMPDIR') or '/var/tmp'}, {}  # nosec B108 - Unreal's own
    try:
        folders['documents'] = documents_from(run_xdg(env), home)
    except (OSError, subprocess.SubprocessError) as exc:
        folders['documents'], errors['documents'] = None, type(exc).__name__
    return {'schema': SCHEMA, 'folders': folders, 'errors': errors}


def probe() -> dict:
    """Resolve the folders of this system."""
    if sys.platform == 'linux':
        return probe_linux(os.environ)
    folders, errors = {}, {}
    if sys.platform != 'win32':
        return {'schema': SCHEMA, 'folders': {}, 'errors': {'platform': sys.platform}}
    import ctypes
    from ctypes import wintypes
    shell32 = ctypes.WinDLL('shell32', use_last_error=True)
    ole32 = ctypes.WinDLL('ole32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    shell32.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE,
                                             ctypes.POINTER(ctypes.c_void_p)]
    shell32.SHGetKnownFolderPath.restype = ctypes.c_long
    ole32.CLSIDFromString.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p]
    ole32.CLSIDFromString.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    kernel32.GetTempPathW.argtypes = [wintypes.DWORD, wintypes.LPWSTR]
    kernel32.GetTempPathW.restype = wintypes.DWORD
    for name, guid_text in FOLDER_IDS:
        folders[name], error = _known_folder(ctypes, shell32, ole32, guid_text)
        if error:
            errors[name] = error
    folders['temp'], error = _temp_path(ctypes, kernel32)
    if error:
        errors['temp'] = error
    return {'schema': SCHEMA, 'folders': folders, 'errors': errors}


def main() -> int:
    try:
        result = probe()
    except Exception as exc:  # noqa: BLE001 - report, never a traceback on stdout
        result = {'schema': SCHEMA, 'folders': {}, 'errors': {'probe': type(exc).__name__}}
    sys.stdout.write(json.dumps(result) + '\n')
    sys.stdout.flush()
    return 0 if not result.get('errors') else 1


if __name__ == '__main__':
    sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))
    sys.exit(main())
