# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unreal command lines on a Linux worker (#749, UL-CMD-1, UL-CMD-2)."""
import dataclasses

import pytest

from sethlans_worker_agent.unreal_executor import command, zen_private
from sethlans_worker_agent.unreal_executor.launch_flags import CommandError
from tests._unreal_system import LINUX, WINDOWS, pin_system

EDITOR = '/opt/Unreal Engines/UE_5.8/Engine/Binaries/Linux/UnrealEditor-Cmd'
CACHE = '/srv/uecache'
UPROJECT = f'{CACHE}/w/0123-s0/Sample/Sample.uproject'
SCRIPT, LOG, PARAMS = f'{CACHE}/j/42/scripts/s.py', f'{CACHE}/j/42/logs/l.log', f'{CACHE}/j/42/params.json'
MAP, QUEUE, MERGED = '/Game/Maps/Main', '/Game/_SethlansFarm/Job42/Q_Job42', [('r.Streaming.PoolSize', '9000')]
LOG_SWITCH = ('-LogCmds=LogVulkanRHI Log, LogRendererCore Log, LogCsvProfiler Display, LogAudio Display, LogMediaUtils Log, '
              'LogNNEDenoiser Error')
CARD = ['-vulkan', '-sm6', '-UseGlobalVulkanLoader', LOG_SWITCH, '-graphicsadapter=2']
ENGINE_TOKEN = ('-ini:Engine:[Zen.AutoLaunch]:DesiredPort=8668,[Zen.AutoLaunch]:RemoteNetworkService=None,'
                '[/Script/LinuxTargetPlatform.LinuxTargetSettings]:+TargetedRHIs=SF_VULKAN_SM6')
LATE_SOUNDS = ',[Core.Log]:LogAudioStreamCaching=Verbose'  # #844: the render of an audio job names its late sounds
KINDS = ('prep', 'warmup', 'render', 'pilot', 'audio')


@pytest.fixture(autouse=True)
def on_linux(monkeypatch):
    pin_system(monkeypatch, LINUX)


@pytest.fixture()
def ctx():
    return command.context_for(EDITOR, CACHE, 8668, graphics_adapter=2)


def build(kind, ctx, uproject=UPROJECT, script=SCRIPT, log=LOG, params=PARAMS):
    if kind == 'prep':
        return command.build_prep(ctx, uproject, script, log, params, MERGED)
    if kind == 'warmup':
        return command.build_warmup(ctx, uproject, script, log, params, MERGED)
    return command.build_render(ctx, uproject, MAP, QUEUE, log, MERGED, pilot_launch=kind == 'pilot',
                                audio=kind == 'audio')


def test_the_whole_line_of_a_render(ctx):
    """UL-CMD-1, UL-CMD-2: every token in order, as the golden test does for Windows."""
    assert list(build('render', ctx).args) == [
        '/opt/Unreal Engines/UE_5.8/Engine/Binaries/Linux/UnrealEditor-Cmd',
        '/srv/uecache/w/0123-s0/Sample/Sample.uproject', '/Game/Maps/Main', '-game',
        '-MoviePipelineConfig=/Game/_SethlansFarm/Job42/Q_Job42', '-windowed', '-resx=1280', '-resy=720',
        '-unattended', '-nosplash', '-NoLoadingScreen', '-log',
        '-ini:Input:[/Script/Engine.InputSettings]:bCaptureMouseOnLaunch=False,'
        '[/Script/Engine.InputSettings]:DefaultViewportMouseCaptureMode=NoCapture,'
        '[/Script/Engine.InputSettings]:DefaultViewportMouseLockMode=DoNotLock',
        '-abslog=/srv/uecache/j/42/logs/l.log', '-RenderOffscreen', '-UDPMESSAGING_TRANSPORT_ENABLE=0',
        '-RCWebControlDisable', '-NoStormSyncServerAutoStart', '-DisablePlugins=SethlansUnreal',
        '-ini:EditorSettings:[/Script/UnrealEd.CrashReportsPrivacySettings]:bSendUnattendedBugReports=False',
        '-nocore', '-vulkan', '-sm6', '-UseGlobalVulkanLoader',
        '-LogCmds=LogVulkanRHI Log, LogRendererCore Log, LogCsvProfiler Display, LogAudio Display, LogMediaUtils Log, '
        'LogNNEDenoiser Error', '-graphicsadapter=2',
        '-ZenDataPath=/srv/uecache/zen/data', '-LocalDataCachePath=/srv/uecache/zen/fs', '-SharedDataCachePath=None',
        '-ini:Engine:[Zen.AutoLaunch]:DesiredPort=8668,[Zen.AutoLaunch]:RemoteNetworkService=None,'
        '[/Script/LinuxTargetPlatform.LinuxTargetSettings]:+TargetedRHIs=SF_VULKAN_SM6',
        '-notraceserver', '-DPCVars=r.Streaming.PoolSize=9000,RCWebInterface.AutoStart=0']


@pytest.mark.parametrize('kind', KINDS)
def test_every_start(ctx, kind):
    """UL-CMD-2: no core dump and the shader model 6 target always; the card switches only with a card."""
    launch = build(kind, ctx)
    args = list(launch.args)
    engine = ENGINE_TOKEN + (LATE_SOUNDS if kind == 'audio' else '')
    assert args.count('-nocore') == 1 and [arg for arg in args if arg.startswith('-ini:Engine:')] == [engine]
    assert [arg for arg in args if arg in CARD] == ([] if kind == 'prep' else CARD)
    assert not [arg for arg in args if arg.lower() == '-dx12' or '\\' in arg]
    assert f'-ZenDataPath={CACHE}/zen/data' in args and f'-LocalDataCachePath={CACHE}/zen/fs' in args
    assert args[0] == EDITOR and args[-1] == '-DPCVars=r.Streaming.PoolSize=9000,RCWebInterface.AutoStart=0'
    assert (launch.cwd, launch.profile) == (CACHE, f'{CACHE}/ueprofile')


def _swap(token, other):
    return lambda args: args.__setitem__(args.index(token), other)


@pytest.mark.parametrize('kind, mutate', [
    *(('render', lambda args, flag=flag: args.remove(flag)) for flag in ['-nocore', *CARD]),
    *(('render', lambda args, flag=flag: args.insert(3, flag)) for flag in ['-nocore', *CARD]),
    *(('prep', lambda args, flag=flag: args.insert(3, flag)) for flag in CARD),
    ('prep', lambda args: args.remove('-nocore')),
    ('render', _swap('-vulkan', '-dx12')),
    ('render', lambda args: args.insert(3, '-DX12')),
    ('render', _swap('-UseGlobalVulkanLoader', '-useglobalvulkanloader')),
    ('render', lambda args: args.insert(len(args) - 1, args.pop(args.index('-sm6')))),       # after the Zen tokens
    ('render', _swap(ENGINE_TOKEN, zen_private.zen_ini_token(8668))),                       # without the target
    ('render', lambda args: args.insert(3, '-ini:Engine:[X]:Y=1')),
])
def test_a_line_that_breaks_a_rule_is_refused(ctx, kind, mutate):
    """UL-CMD-2: each switch exactly once, in its place, and none of Windows'."""
    args = list(build(kind, ctx).args)
    command.validate_args(args, ctx, phase=kind)
    mutate(args)
    with pytest.raises(CommandError):
        command.validate_args(args, ctx, phase=kind)


@pytest.mark.parametrize('kind, token', [
    ('render', '-LogCmds=LogVulkanRHI off'), ('render', '-logcmds=X'), ('prep', '-LOGCMDS=LogPython off'),
    ('warmup', '-Foo=-LogCmds=X'), ('render', LOG_SWITCH.replace(' Log', '  Log')), ('render', '-Foo=a b'),
    ('prep', '-LogCmds=LogVulkanRHI Log'),
])
def test_no_other_token_sets_what_unreal_logs_or_holds_a_space(ctx, kind, token):
    """UL-CARD-4: the card is read from the log; the worker's own token is the one exception to the rule on spaces."""
    args = list(build(kind, ctx).args)
    args.insert(3, token)
    with pytest.raises(CommandError):
        command.validate_args(args, ctx, phase=kind)


@pytest.mark.parametrize('flag', [LOG_SWITCH, '-nocore', '-vulkan', '-sm6', '-UseGlobalVulkanLoader'])
@pytest.mark.parametrize('phase', ['prep', 'render'])
def test_no_windows_line_carries_a_linux_switch(monkeypatch, flag, phase):
    """UL-CMD-2, UL-WIN-1."""
    pin_system(monkeypatch, WINDOWS)
    ctx = command.context_for('C:\\UE\\Cmd.exe', 'D:\\ue', 8668, graphics_adapter=0)
    launch = build(phase, ctx, 'D:\\ue\\p.uproject', 'D:\\ue\\s.py', 'D:\\ue\\l.log', 'D:\\ue\\p.json')
    args = list(launch.args)
    args.insert(3, flag)
    with pytest.raises(CommandError, match='on Windows must not carry|whitespace'):
        command.validate_args(args, ctx, phase=phase)


@pytest.mark.parametrize('name, value', [
    ('uproject', 'D:\\ue\\p.uproject'), ('uproject', 'srv/p.uproject'), ('uproject', '/srv//p.uproject'),
    ('uproject', '/srv/../p.uproject'), ('log', 'D:\\ue\\l.log'), ('log', '/srv\\l.log'),
    ('script', '/tmp/s.py'), ('script', f'{CACHE}x/s.py'), ('script', f'{CACHE}/a+b.py'), ('params', 'params.json'),
])
def test_paths_of_the_wrong_kind_are_refused(ctx, name, value):
    """UL-CMD-1: a Windows path, a relative one, '..', '//', or a script outside the cache."""
    with pytest.raises(CommandError):
        build('prep', ctx, **{name: value})


def test_a_linux_path_is_refused_on_windows(monkeypatch):
    """UL-CMD-1, the reverse."""
    pin_system(monkeypatch, WINDOWS)
    ctx = command.context_for('C:\\UE\\Cmd.exe', 'D:\\ue', 8668, graphics_adapter=0)
    with pytest.raises(CommandError, match='absolute local path'):
        build('render', ctx, UPROJECT, log='D:\\ue\\l.log')


def test_further_engine_settings_of_a_launch_join_the_one_token(ctx):
    """UL-CMD-2: later settings follow the shader model target; the check knows them."""
    more = dataclasses.replace(ctx, engine_settings=(('SystemSettings', 'r.VRS.EnableSoftware', '1'),))
    args = build('prep', more).args
    assert ENGINE_TOKEN + ',[SystemSettings]:r.VRS.EnableSoftware=1' in args
    with pytest.raises(CommandError):
        command.validate_args(args, ctx, phase='prep')


@pytest.mark.parametrize('entry', [('', 'k', 'v'), ('S', '', 'v'), ('S]', 'k', 'v'), ('S', 'k=x', 'v'),
                                   ('S', 'k', 'a b'), ('S', 'k', 'a,[X]:Y=1'), ('S', 'k', '"v"'), ('S', 'k', 'v\n')])
def test_a_setting_the_token_cannot_carry_is_refused(ctx, entry):
    """UL-CMD-2: it would end early or set something else."""
    with pytest.raises(CommandError, match='cannot be given on the command line'):
        build('prep', dataclasses.replace(ctx, engine_settings=(entry,)))
