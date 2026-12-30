# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
UE command lines and launch environments (Unreal foundation FR-UE-6,
FR-UE-7, FR-UE-8, FR-UE-9, FR-UE-26, FR-UE-27).

Every UE launch (prep, warm-up, render, pilot render) is built by **one**
function, ``_finish``, which appends, in this order and exactly once::

    -RenderOffscreen                           warm-up and render (headless; not the prep commandlet)
    -UDPMESSAGING_TRANSPORT_ENABLE=0           every launch (no UdpMessaging listener, #233)
    -RCWebControlDisable                       every launch (no Remote Control servers)
    -NoStormSyncServerAutoStart                every launch (no Storm Sync server)
    -DisablePlugins=SethlansUnreal             every launch (UP-MW-1; UE reads only the first such token)
    -ini:EditorSettings:...=False              every launch: no crash report is sent (#730)
    [-nocore]                                  Linux, every launch: no core dump (#749)
    -dx12 -graphicsadapter=<N>                 warm-up and render: DX12 on the chosen card (FR-CU-2, B5);
                                               Linux: -vulkan -sm6 -UseGlobalVulkanLoader -graphicsadapter=<N>
    [-csvCaptureFrames=5000000 -csvGpuStats]   pilot render only
                                               (an audio job's render has farm_defaults.AUDIO_FLAGS after
                                               RENDER_FLAGS, in its head; FR-SA-4)
    *zen_private.zen_flags(CACHE_DIR, port, slot)  the job's slot's Zen folders and port; its -ini:Engine: token
                                               also has the system's engine settings and the launch's own
    *user_state.isolation_args()               (-notraceserver)
    -DPCVars=<merged>,<NETWORK_CVARS>          always last

and builds the environment with ``launch_env.build(P, params)``, ``P`` the
slot's farm profile. The switches and the shape of a path come from
``system_table``; what follows describes Windows. No launch path can omit
any of it. Slot 0's launch is byte-identical to the single-slot launch
(render per card AC-4).
``validate_args`` re-checks the result and raises ``CommandError``:

* no token contains ``"``, NUL or a control character;
* ``args[0]`` equals the detected install's ``editor_cmd`` exactly and is
  the only token allowed whitespace, apart from ``-ExecCmds=py <path>``;
* every path (``.uproject``, ``-abslog=``, ``-script=``, the ``-ExecCmds``
  path, ``-ZenDataPath=``, ``-LocalDataCachePath=``, ``SETHLANS_UE_JOB_PARAMS``)
  matches ``^[A-Za-z]:\\`` with no ``.`` or ``..`` component; the script
  paths lie under ``CACHE_DIR`` and match the FR-WC-3 allowlist;
* the Zen tokens, ``-notraceserver``, ``-DisablePlugins=SethlansUnreal``,
  the crash report switch, (warm-up and render) ``-dx12`` and
  ``-graphicsadapter=N`` with ``N`` 0-63, and (pilot) the CSV tokens appear
  exactly once each, in the order above, and ``-unattended`` exactly once; no
  other token contains ``disableplugins=``; the prep carries neither adapter
  token; the audio flags only on an audio render; no other ``-ini:Engine:``,
  ``-ini:EditorSettings:``, ``-ZenDataPath=``, ``-LocalDataCachePath=`` or ``-csv`` token appears;
* ``-DPCVars=`` is the last token and sets each of ``farm_defaults.NETWORK_CVARS`` once, to its value.

Commands are lists for ``Popen(shell=False)``; nothing job-derived is
interpolated into Python source (FR-UE-7).
"""
import re
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence, Tuple

from sethlans_worker_agent import env_cleanup
from sethlans_worker_agent.unreal_executor import (
    farm_defaults, launch_env, pilot, system_table, user_state, zen_private)
from sethlans_worker_agent.unreal_executor.launch_flags import (  # CommandError is part of this module's API
    ADAPTER_PHASES, CommandError, adapter_flags, check_audio_flags, check_phase_flags, positions)
from shared.unreal import validation

PHASES = ('prep', 'warmup', 'render')
DPCVARS = '-DPCVars='
EXEC_PY = '-ExecCmds=py '
_CONTROL = re.compile(r'[\x00-\x1f\x7f"]')
_WHITESPACE = re.compile(r'\s')
_PATH_PREFIXES = ('-abslog=', '-script=', '-zendatapath=', '-localdatacachepath=')


@dataclass(frozen=True)
class LaunchContext:
    editor_cmd: str     # str(EngineInstall.editor_cmd), never job data
    cache_dir: str      # CACHE_DIR (validated by FR-WC-3)
    zen_port: int       # the slot's port: config_unreal.ZEN_PORT + slot
    profile: str        # user_state.profile_dir(CACHE_DIR, slot)
    graphics_adapter: Optional[int] = None  # the chosen card's number (Windows: DXGI index; adapter_choice, FR-CU-1)
    slot: int = 0       # the job's Unreal slot (FR-PC-SLOT-2): its Zen folders and farm profile
    engine_settings: Tuple[system_table.IniEntry, ...] = ()  # more entries for the -ini:Engine: token, after the system's


@dataclass(frozen=True)
class UeLaunch:
    phase: str
    pilot: bool
    args: Tuple[str, ...]
    env: Mapping[str, str]
    cwd: str
    profile: str


def context_for(editor_cmd, cache_dir, zen_port: int, graphics_adapter: Optional[int] = None,
                slot: int = 0) -> LaunchContext:
    return LaunchContext(str(editor_cmd), str(cache_dir), int(zen_port),
                         str(user_state.profile_dir(cache_dir, slot)), graphics_adapter, slot)


def context_for_slot(editor_cmd, slot, graphics_adapter: Optional[int] = None) -> LaunchContext:
    """The launch context of ``slot`` (a ``slot.Slot``): its cache, port, profile and number."""
    return context_for(editor_cmd, slot.cache_dir, slot.zen_port, graphics_adapter, slot.n)


def dpcvars_token(merged: Sequence[Tuple[str, str]]) -> str:
    """``-DPCVars=k=v,...``; every name and value re-validated (FR-UE-5); ``NETWORK_CVARS`` last, whatever ``merged`` says."""
    pairs = list(merged)
    if not pairs:
        raise CommandError("a UE launch needs at least the farm CVars")
    try:
        checked = validation.validate_cvars(dict(pairs))
    except ValueError as exc:
        raise CommandError(str(exc)) from exc
    if len(checked) != len(pairs):
        raise CommandError("a CVar is listed twice")
    fixed = farm_defaults.NETWORK_CVARS
    own = {name.casefold() for name in fixed}
    values = [(name, checked[name]) for name, _value in pairs if name.casefold() not in own] + list(fixed.items())
    return DPCVARS + ','.join(f"{name}={value}" for name, value in values)


def _is_abs(path: str) -> bool:
    """The system's form (Windows: ``X:\\`` with backslashes only), no ``.`` or ``..`` component (Sec S7)."""
    if not system_table.current().absolute_path.fullmatch(path):
        return False
    return not any(part in ('.', '..') for part in re.split(r'[\\/]', path))


def _under_cache(path: str, cache_dir: str) -> bool:
    record = system_table.current()
    paths = record.paths
    root = paths.normcase(paths.normpath(cache_dir)).rstrip(paths.sep) + paths.sep
    return paths.normcase(path).startswith(root) and bool(record.cache_path.fullmatch(path))


def _require_abs(value: str, what: str) -> None:
    if not _is_abs(value):
        raise CommandError(f"{what} must be an absolute local path without '.' or '..' ({value!r})")


def _check_exec_py(token: str, ctx: LaunchContext) -> None:
    script = token[len(EXEC_PY):]
    _require_abs(script, "the -ExecCmds script")
    if not _under_cache(script, ctx.cache_dir):
        raise CommandError("the -ExecCmds script must be under CACHE_DIR (FR-WC-3 allowlist)")


def _check_paths(token: str, ctx: LaunchContext) -> None:
    lowered = token.lower()
    for prefix in _PATH_PREFIXES:
        if lowered.startswith(prefix):
            _require_abs(token[len(prefix):], prefix.rstrip('='))
    if lowered.startswith('-script=') and not _under_cache(token[len('-script='):], ctx.cache_dir):
        raise CommandError("the -script path must be under CACHE_DIR (FR-WC-3 allowlist)")


def _check_token(index: int, token: str, ctx: LaunchContext) -> None:
    if not isinstance(token, str) or not token:
        raise CommandError(f"token {index} is empty or not a string")
    if _CONTROL.search(token):
        raise CommandError(f"token {index} contains a quote or a control character")
    if index == 0:
        if token != ctx.editor_cmd:
            raise CommandError("args[0] is not the detected UnrealEditor-Cmd program")
    elif token.lower().startswith(EXEC_PY.lower()):
        _check_exec_py(token, ctx)
    elif _WHITESPACE.search(token) and token not in system_table.current().card_flags:  # Linux: its -LogCmds= token
        raise CommandError(f"token {index} contains whitespace")
    else:
        _check_paths(token, ctx)


def _exactly_once(args: Sequence[str], value: str, prefix: Optional[str] = None) -> int:
    folded = (prefix or value).lower()
    found = positions(args, lambda t: t.lower().startswith(folded) if prefix else t.lower() == folded)
    if len(found) != 1 or args[found[0]] != value:
        raise CommandError(f"{value!r} must appear exactly once (found {len(found)})")
    return found[0]


def _zen_flags(ctx: LaunchContext, audio: bool = False) -> Tuple[str, str, str, str]:
    """The slot's Zen tokens; the engine settings of the system and of this launch go into the one ini token, for an audio
    render with those that name its late sounds (#844)."""
    own = ctx.engine_settings + (farm_defaults.AUDIO_ENGINE_SETTINGS if audio else ())
    try:
        return zen_private.zen_flags(ctx.cache_dir, ctx.zen_port, ctx.slot,
                                     system_table.current().engine_settings + own)
    except ValueError as exc:
        raise CommandError(str(exc)) from exc


def _check_order(args: Sequence[str], ctx: LaunchContext, pilot_launch: bool, phase: Optional[str] = None,
                 audio: bool = False) -> None:
    data, fs, shared, ini = _zen_flags(ctx, audio)
    zen = [_exactly_once(args, data, '-zendatapath='), _exactly_once(args, fs, '-localdatacachepath='),
           _exactly_once(args, shared, '-shareddatacachepath='), _exactly_once(args, ini, '-ini:engine:')]
    trace = _exactly_once(args, user_state.NOTRACESERVER)
    last = len(args) - 1
    if positions(args, lambda t: t.startswith(DPCVARS)) != [last]:
        raise CommandError("-DPCVars= must be the last token, exactly once")
    if not max(zen) < trace < last:
        raise CommandError("the Zen tokens, then -notraceserver, must precede -DPCVars=")
    csv = positions(args, lambda t: t.lower().startswith('-csv'))
    if pilot_launch:
        flags = [_exactly_once(args, flag) for flag in pilot.PILOT_CSV_FLAGS]
        if len(csv) != len(flags) or not max(flags) < min(zen):
            raise CommandError("a pilot render carries exactly the CSV tokens, before the Zen tokens")
    elif csv:
        raise CommandError("only a pilot render may carry -csv tokens")
    check_phase_flags(args, phase, min(zen))
    check_audio_flags(args, audio, min(zen))


def validate_args(args: Sequence[str], ctx: LaunchContext, pilot_launch: bool = False,
                  phase: Optional[str] = None, audio: bool = False) -> None:
    """FR-UE-7 rules on a complete UE command line (``phase`` adds the headless and adapter rules, ``launch_flags``).

    Raises ``CommandError``.
    """
    if len(args) < 3:
        raise CommandError("a UE command line needs the editor, the project and switches")
    for index, token in enumerate(args):
        _check_token(index, token, ctx)
    _require_abs(args[1], "the .uproject path")
    if not args[1].lower().endswith('.uproject'):
        raise CommandError("args[1] must be the .uproject path")
    _check_order(args, ctx, pilot_launch, phase, audio)


def _finish(ctx: LaunchContext, phase: str, head: Sequence[str], merged, params_path,
            pilot_launch: bool = False, audio: bool = False) -> UeLaunch:
    """The single place every UE launch's tail and environment are built (req. 10, 11)."""
    if phase not in PHASES:
        raise CommandError(f"unknown phase {phase!r}")
    args = list(head)
    if phase in farm_defaults.HEADLESS_PHASES:
        args += list(farm_defaults.HEADLESS_FLAGS)
    args += list(farm_defaults.NETWORK_FLAGS)
    args += list(farm_defaults.PLUGIN_FLAGS)
    args += list(farm_defaults.CRASH_REPORT_FLAGS)
    args += list(system_table.current().start_flags)
    if phase in ADAPTER_PHASES:
        args += adapter_flags(ctx.graphics_adapter)
    if pilot_launch:
        args += list(pilot.PILOT_CSV_FLAGS)
    args += list(_zen_flags(ctx, audio))
    args += list(user_state.isolation_args())
    args.append(dpcvars_token(merged))
    validate_args(args, ctx, pilot_launch, phase, audio)
    if params_path is not None:
        _require_abs(str(params_path), env_cleanup.UNREAL_PARAMS_VAR)
    env = launch_env.build(ctx.profile, None if params_path is None else str(params_path))
    launch_env.check(env, ctx.profile)
    return UeLaunch(phase=phase, pilot=pilot_launch, args=tuple(args), env=env, cwd=ctx.cache_dir,
                    profile=ctx.profile)


def build_prep(ctx: LaunchContext, uproject, script, log_path, params_path, merged) -> UeLaunch:
    """FR-UE-8: the PythonScript commandlet prep (0 VRAM, no window)."""
    head = [ctx.editor_cmd, str(uproject), '-run=pythonscript', f'-script={script}',
            '-unattended', '-nosplash', '-log', f'-abslog={log_path}']
    return _finish(ctx, 'prep', head, merged, params_path)


def build_warmup(ctx: LaunchContext, uproject, script, log_path, params_path, merged) -> UeLaunch:
    """FR-UE-9: the editor warm-up (``-ExecCmds="py <script>"``)."""
    head = [ctx.editor_cmd, str(uproject), '-unattended', '-nosplash', '-log', f'-abslog={log_path}',
            f'{EXEC_PY}{script}']
    return _finish(ctx, 'warmup', head, merged, params_path)


def build_render(ctx: LaunchContext, uproject, map_path: str, queue_asset: str, log_path, merged,
                 pilot_launch: bool = False, audio: bool = False) -> UeLaunch:
    """FR-UE-6: bench.ps1's render line (CSV only for a pilot; the audio flags only for an audio job, FR-SA-4)."""
    for value, what in ((map_path, 'map'), (queue_asset, 'queue asset')):
        try:
            validation.validate_object_path(value)
        except ValueError as exc:
            raise CommandError(f"invalid {what}: {exc}") from exc
    if map_path.startswith('-'):
        raise CommandError("the map must not start with '-'")
    head = [ctx.editor_cmd, str(uproject), map_path, '-game', f'-MoviePipelineConfig={queue_asset}',
            *farm_defaults.RENDER_FLAGS, *(farm_defaults.AUDIO_FLAGS if audio else ()), f'-abslog={log_path}']
    return _finish(ctx, 'render', head, merged, None, pilot_launch=pilot_launch, audio=audio)
