# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
UL-WIN-1 (#749): what a Windows worker gives Unreal, spelled out in full.

The five kinds of start, the complete environment and the farm profile were
recorded before the worker learned about other systems. Every value here is a
literal: a change of any of them changes farm renders on Windows.
"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import env_cleanup
from sethlans_worker_agent.unreal_executor import (
    command, pilot_csv, profile_config, profile_housekeeping, user_state, zen_private)

EDITOR = r'C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe'
UPROJECT = r'D:\uecache\w\0123456789abcdef1a2b3c4d-s0\Sample\Sample.uproject'
SCRIPT, LOG = r'D:\uecache\j\42-1a2b3c4d\scripts\s.py', r'D:\uecache\j\42-1a2b3c4d\logs\l.log'
PARAMS = r'D:\uecache\j\42-1a2b3c4d\params.json'
MAP, QUEUE = '/Game/Maps/Main', '/Game/_SethlansFarm/Job42/Q_Job42'
MERGED = [('gc.TimeBetweenPurgingPendingKillObjects', '4'), ('r.Streaming.PoolSize', '9000')]

INPUT = ('-ini:Input:[/Script/Engine.InputSettings]:bCaptureMouseOnLaunch=False,'
         '[/Script/Engine.InputSettings]:DefaultViewportMouseCaptureMode=NoCapture,'
         '[/Script/Engine.InputSettings]:DefaultViewportMouseLockMode=DoNotLock')
EVERY = ['-UDPMESSAGING_TRANSPORT_ENABLE=0', '-RCWebControlDisable', '-NoStormSyncServerAutoStart',
         '-DisablePlugins=SethlansUnreal',
         '-ini:EditorSettings:[/Script/UnrealEd.CrashReportsPrivacySettings]:bSendUnattendedBugReports=False']
CARD = ['-dx12', '-graphicsadapter=1']
CSV = ['-csvCaptureFrames=5000000', '-csvGpuStats']
TAIL = [r'-ZenDataPath=D:\uecache\zen\data', r'-LocalDataCachePath=D:\uecache\zen\fs', '-SharedDataCachePath=None',
        '-ini:Engine:[Zen.AutoLaunch]:DesiredPort=8668,[Zen.AutoLaunch]:RemoteNetworkService=None', '-notraceserver',
        '-DPCVars=gc.TimeBetweenPurgingPendingKillObjects=4,r.Streaming.PoolSize=9000,RCWebInterface.AutoStart=0']
RENDER = [EDITOR, UPROJECT, MAP, '-game', f'-MoviePipelineConfig={QUEUE}', '-windowed', '-resx=1280', '-resy=720',
          '-unattended', '-nosplash', '-NoLoadingScreen', '-log', INPUT]
AUDIO = ['-deterministicaudio', '-audiomixer', '-AudioCallbackBufferFrameSize=32', '-AudioNumBuffersToEnqueue=2']
# #844: the render of an audio job names its late sounds, in the one engine token
AUDIO_TAIL = [f'{arg},[Core.Log]:LogAudioStreamCaching=Verbose' if arg.startswith('-ini:Engine:') else arg for arg in TAIL]
GOLDEN = {
    'prep': [EDITOR, UPROJECT, '-run=pythonscript', f'-script={SCRIPT}', '-unattended', '-nosplash', '-log',
             f'-abslog={LOG}'] + EVERY + TAIL,
    'warmup': [EDITOR, UPROJECT, '-unattended', '-nosplash', '-log', f'-abslog={LOG}', f'-ExecCmds=py {SCRIPT}',
               '-RenderOffscreen'] + EVERY + CARD + TAIL,
    'render': RENDER + [f'-abslog={LOG}', '-RenderOffscreen'] + EVERY + CARD + TAIL,
    'pilot': RENDER + [f'-abslog={LOG}', '-RenderOffscreen'] + EVERY + CARD + CSV + TAIL,
    'audio': RENDER + AUDIO + [f'-abslog={LOG}', '-RenderOffscreen'] + EVERY + CARD + AUDIO_TAIL,
}

WORKER_ENV = {
    'PATH': r'C:\app\_internal;C:\Windows\System32;C:\Windows', 'SystemRoot': r'C:\Windows', 'windir': r'C:\Windows',
    'NUMBER_OF_PROCESSORS': '16', 'ProgramData': r'C:\ProgramData', 'USERNAME': 'render', 'MY_TOOL_TOKEN': 'kept',
    'USERPROFILE': r'C:\Users\render', 'LocalAppData': r'C:\Users\render\AppData\Local', 'temp': r'C:\Temp',
    'HOMEDRIVE': 'C:', 'PYTHONPATH': r'C:\py', '_MEIPASS2': r'C:\app\_internal', 'UE-ZenDataPath': r'E:\zen',
    'SETHLANS_API_TOKEN': 'secret', 'SETHLANS_UNREAL_LINUX_TEST': '1',
}
GOLDEN_ENV = {
    'PATH': r'C:\Windows\System32;C:\Windows', 'SystemRoot': r'C:\Windows', 'windir': r'C:\Windows',
    'NUMBER_OF_PROCESSORS': '16', 'ProgramData': r'C:\ProgramData', 'USERNAME': 'render', 'MY_TOOL_TOKEN': 'kept',
    'USERPROFILE': r'D:\uecache\ueprofile\Profile', 'LOCALAPPDATA': r'D:\uecache\ueprofile\Profile\AppData\Local',
    'APPDATA': r'D:\uecache\ueprofile\Profile\AppData\Roaming', 'HOMEDRIVE': 'D:',
    'HOMEPATH': r'\uecache\ueprofile\Profile', 'TEMP': r'D:\uecache\ueprofile\Temp',
    'TMP': r'D:\uecache\ueprofile\Temp',
}


@pytest.fixture()
def launches(monkeypatch):
    """The five starts of one job, built from the worker environment above."""
    monkeypatch.setattr(env_cleanup, 'os', SimpleNamespace(environ=WORKER_ENV, pathsep=';'))
    ctx = command.context_for(EDITOR, r'D:\uecache', 8668, graphics_adapter=1)
    return {'prep': command.build_prep(ctx, UPROJECT, SCRIPT, LOG, PARAMS, MERGED),
            'warmup': command.build_warmup(ctx, UPROJECT, SCRIPT, LOG, PARAMS, MERGED),
            'render': command.build_render(ctx, UPROJECT, MAP, QUEUE, LOG, MERGED),
            'pilot': command.build_render(ctx, UPROJECT, MAP, QUEUE, LOG, MERGED, pilot_launch=True),
            'audio': command.build_render(ctx, UPROJECT, MAP, QUEUE, LOG, MERGED, audio=True)}


@pytest.mark.parametrize('kind', sorted(GOLDEN))
def test_command_line(launches, kind):
    """UL-WIN-1: every token of every kind of start, in order."""
    assert list(launches[kind].args) == GOLDEN[kind]
    assert launches[kind].cwd == r'D:\uecache' and launches[kind].profile == r'D:\uecache\ueprofile'


@pytest.mark.parametrize('kind', sorted(GOLDEN))
def test_environment(launches, kind):
    """UL-WIN-1: the whole environment; only the starts that run a script name the job's parameters."""
    params = {'SETHLANS_UE_JOB_PARAMS': PARAMS} if kind in ('prep', 'warmup') else {}
    assert launches[kind].env == {**GOLDEN_ENV, **params}


def _below(root, paths):
    return [Path(path).relative_to(root).as_posix() for path in paths]


def test_profile_folders(tmp_path):
    """UL-WIN-1: the folders made in the farm profile, nothing else, and where each reader looks in it."""
    profile = tmp_path / 'ueprofile'
    assert user_state.ensure_profile(profile) == 8
    assert sorted(_below(profile, profile.rglob('*'))) == [
        'Profile', 'Profile/AppData', 'Profile/AppData/Local', 'Profile/AppData/LocalLow', 'Profile/AppData/Roaming',
        'Profile/Documents', 'Temp']
    assert _below(profile, profile_config.config_layers(profile)) == [
        'Profile/AppData/Local/UnrealEngine/5.8/Saved/Config',
        'Profile/AppData/Local/Unreal Engine/Engine/Config', 'Profile/Documents/Unreal Engine/Engine/Config']
    assert ['/'.join(parts) for parts in profile_housekeeping.trimmed_dirs()] == [
        'Profile/AppData/Local/UnrealEngine/5.8/Saved/Logs',
        'Profile/AppData/Local/UnrealEngine/5.8/Saved/crash-reports']
    assert _below(profile, [pilot_csv.csv_dir(profile)]) == [
        'Profile/AppData/Local/UnrealEngine/5.8/Saved/Profiling/CSV']


def test_expected_folders_and_zen_files():
    """UL-WIN-1: what the known-folder check compares with, and the Zen programs the clean-up spares."""
    assert user_state.expected_known_folders(r'D:\uecache\ueprofile') == {
        'local_appdata': r'D:\uecache\ueprofile\Profile\AppData\Local',
        'roaming_appdata': r'D:\uecache\ueprofile\Profile\AppData\Roaming',
        'documents': r'D:\uecache\ueprofile\Profile\Documents', 'temp': r'D:\uecache\ueprofile\Temp'}
    assert zen_private.zenserver_images([r'C:\UE_5.8'], r'D:\uecache\ueprofile') == {
        r'c:\ue_5.8\engine\binaries\win64\zenserver.exe',
        r'd:\uecache\ueprofile\profile\appdata\local\unrealengine\common\zen\install\zenserver.exe'}


def test_engine_startup_sections(tmp_path):
    """UL-WIN-1: the sections of the engine's ``ConsoleVariables.ini`` that Unreal applies on Windows."""
    ini = tmp_path / 'Engine' / 'Config' / 'ConsoleVariables.ini'
    ini.parent.mkdir(parents=True)
    ini.write_text('[Startup]\na=1\n[Startup_Windows]\nb=1\n[Startup_Linux]\nc=1\n[Startup_Mac]\nd=1\n')
    assert profile_config.count_engine_cvars(tmp_path).names == ('a', 'b')
