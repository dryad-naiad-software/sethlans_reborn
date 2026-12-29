# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The per-phase switches of a UE command line and their rules (Unreal
foundation FR-UE-7; #233; card selection FR-CU-2, B5, C-15).

``command._finish`` appends them and ``command.validate_args`` checks them
through ``check_phase_flags``; each must come before the Zen tokens:

* ``-RenderOffscreen``: warm-up and render exactly once; never the prep
  commandlet (it has no Slate app);
* ``farm_defaults.NETWORK_FLAGS`` (``-UDPMESSAGING_TRANSPORT_ENABLE=0``,
  ``-RCWebControlDisable``, ``-NoStormSyncServerAutoStart``): every launch
  exactly once each, and ``-DPCVars=`` sets each of ``NETWORK_CVARS`` once;
* ``-DisablePlugins=SethlansUnreal`` (UP-MW-1): every launch exactly once,
  and no other token may contain ``disableplugins=``: UE reads only the
  first match anywhere in its command line, so a second token, or a path
  holding the word, would decide which plugins stay off;
* ``farm_defaults.CRASH_REPORT_FLAGS`` (#730): every launch exactly once, and
  no other token may set an ``EditorSettings`` value (UE applies every such
  token, the last one wins). It only works together with ``-unattended``, so
  every launch carries that exactly once too;
* ``-dx12`` and ``-graphicsadapter=<N>``: warm-up and render exactly once
  each, ``N`` an integer 0-63 made by the worker (the chosen card's DXGI
  index, ``adapter_choice``); never the prep. ``-dx12`` is always passed on
  Windows, so a project whose default RHI is DX11 or Vulkan renders with
  DX12 on the farm and logs the D3D12 adapter it chose;
* a system whose card switches hold a ``-LogCmds=`` token (Linux): no other
  token of any start may contain ``logcmds=``, which UE finds anywhere too;
* no other token may contain ``graphicsadapter=`` or ``gpupreference=``
  (UE finds both anywhere in its command line);
* ``farm_defaults.AUDIO_FLAGS`` (sequence rendering FR-SA-4): an audio
  job's render exactly once each, as given, before the Zen tokens; no other
  launch carries any of them (``check_audio_flags``).

``CommandError`` lives here so both modules raise the same type; ``command``
re-exports it.
"""
import re
from typing import Optional, Sequence

from sethlans_worker_agent.unreal_executor import farm_defaults, system_table

HEADLESS = farm_defaults.HEADLESS_FLAGS[0]
ADAPTER_PHASES = ('warmup', 'render')
ADAPTER_PREFIX = '-graphicsadapter'
MAX_ADAPTER = 63
_ADAPTER = re.compile(r'-graphicsadapter=(0|[1-9][0-9]?)', re.ASCII)
STEERING = ('graphicsadapter=', 'gpupreference=')
PLUGIN_WORD = 'disableplugins='
LOG_WORD = 'logcmds='
UNATTENDED = '-unattended'
EDITOR_SETTINGS_PREFIX = '-ini:editorsettings:'
AUDIO_NAMES = tuple(flag.split('=', 1)[0].lower() for flag in farm_defaults.AUDIO_FLAGS)


class CommandError(ValueError):
    """A UE command line or launch environment breaks an FR-UE-7 rule."""


def positions(args: Sequence[str], predicate) -> list:
    return [index for index, token in enumerate(args) if predicate(token)]


def adapter_flags(index) -> list:
    """The system's card switches (Windows: ``-dx12``) and ``-graphicsadapter=<N>`` for a warm-up or render.

    ``N`` is a worker-made integer 0-63.
    """
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index <= MAX_ADAPTER:
        raise CommandError(f"a warm-up or render launch needs the chosen card's number 0-{MAX_ADAPTER} "
                           "(on Windows its DXGI index)")
    return [*system_table.current().card_flags, f'{ADAPTER_PREFIX}={index}']


def _check_headless(args: Sequence[str], phase: str, first_zen: int) -> None:
    found = positions(args, lambda t: t.lower() == HEADLESS.lower())
    if phase in farm_defaults.HEADLESS_PHASES:
        if len(found) != 1 or args[found[0]] != HEADLESS or not found[0] < first_zen:
            raise CommandError(f"a {phase} launch must carry {HEADLESS} exactly once, before the Zen tokens")
    elif found:
        raise CommandError(f"a {phase} launch must not carry {HEADLESS}")


def _check_network(args: Sequence[str], first_zen: int) -> None:
    for flag in farm_defaults.NETWORK_FLAGS:
        name = flag.split('=', 1)[0].lower()
        found = positions(args, lambda t: t.split('=', 1)[0].lower() == name)
        if len(found) != 1 or args[found[0]] != flag or not found[0] < first_zen:
            raise CommandError(f"every launch must carry {flag} exactly once, before the Zen tokens")


def _check_network_cvars(args: Sequence[str]) -> None:
    """Farm launches start no remote control servers: the last token (``-DPCVars=``) sets each CVar once, as given."""
    pairs = [pair.partition('=') for pair in args[-1].partition('=')[2].split(',')]
    for name, value in farm_defaults.NETWORK_CVARS.items():
        if [found for key, _, found in pairs if key.lower() == name.lower()] != [value]:
            raise CommandError(f"every launch must set {name}={value} exactly once")


def _check_plugins(args: Sequence[str], first_zen: int) -> None:
    """UP-MW-1: one ``-DisablePlugins=`` token, the worker's own, before the Zen tokens."""
    flag = farm_defaults.PLUGIN_FLAGS[0]
    found = positions(args, lambda t: isinstance(t, str) and PLUGIN_WORD in t.lower())
    if len(found) != 1 or args[found[0]] != flag or not found[0] < first_zen:
        good = next((i for i in found if args[i] == flag and i < first_zen), None)
        named = ''.join(f"; token {i}: {args[i][:80]!r}" for i in found if i != good)
        raise CommandError(f"every launch must carry {flag} exactly once, before the Zen tokens, "
                           f"and no other token may contain {PLUGIN_WORD!r} (found {len(found)}){named}")


def _check_crash_reports(args: Sequence[str], first_zen: int) -> None:
    """#730: the worker's own crash report switch, once, before the Zen tokens, with ``-unattended``."""
    flag = farm_defaults.CRASH_REPORT_FLAGS[0]
    found = positions(args, lambda t: t.lower().startswith(EDITOR_SETTINGS_PREFIX))
    if len(found) != 1 or args[found[0]] != flag or not found[0] < first_zen:
        raise CommandError(f"every launch must carry {flag} exactly once, before the Zen tokens, "
                           f"and no other {EDITOR_SETTINGS_PREFIX} token (found {len(found)})")
    if len(positions(args, lambda t: t.lower() == UNATTENDED)) != 1:
        raise CommandError(f"every launch must carry {UNATTENDED} exactly once")


def _check_system(args: Sequence[str], phase: Optional[str], first_zen: int) -> None:
    """#749: the running system's switches exactly once each, before the Zen tokens; none of another system's."""
    record = system_table.current()
    foreign = system_table.foreign_flags(record)
    wrong = positions(args, lambda t: t.lower() in foreign)
    if wrong:
        raise CommandError(f"a launch on {record.label} must not carry {args[wrong[0]]}")
    for flag in record.start_flags:
        _check_once(args, flag, "every", first_zen)
    if phase is None:
        return
    adapter = positions(args, lambda t: t.lower().startswith(ADAPTER_PREFIX))
    if phase not in ADAPTER_PHASES:
        card = {flag.lower() for flag in record.card_flags}
        if adapter or positions(args, lambda t: t.lower() in card):
            raise CommandError(f"a {phase} launch must not carry {', '.join(record.card_flags)} or {ADAPTER_PREFIX}")
        return
    for flag in record.card_flags:
        _check_once(args, flag, f"a {phase}", first_zen)
    match = _ADAPTER.fullmatch(args[adapter[0]]) if len(adapter) == 1 else None
    if match is None or int(match.group(1)) > MAX_ADAPTER or not adapter[0] < first_zen:
        raise CommandError(f"a {phase} launch must carry {ADAPTER_PREFIX}=N (N 0-{MAX_ADAPTER}) exactly once, "
                           "before the Zen tokens")


def _check_once(args: Sequence[str], flag: str, whose: str, first_zen: int) -> None:
    found = positions(args, lambda t: t.lower() == flag.lower())
    if len(found) != 1 or args[found[0]] != flag or not found[0] < first_zen:
        raise CommandError(f"{whose} launch must carry {flag} exactly once, before the Zen tokens")


def _check_steering(args: Sequence[str]) -> None:
    """UE finds ``graphicsadapter=`` and ``gpupreference=`` anywhere in its command line (case-insensitive
    substring search), so no token but the worker's own ``-graphicsadapter=N`` may contain either:
    ``-gpupreference=`` would reorder the list and the logged index would still equal ``N`` on another card."""
    for index, token in enumerate(args):
        lowered = token.lower() if isinstance(token, str) else ''
        if any(word in lowered for word in STEERING) and not _ADAPTER.fullmatch(token):
            raise CommandError(f"token {index} must not choose a graphics adapter")


def _check_log_switch(args: Sequence[str]) -> None:
    """The worker reads the card from log lines, so on a system with its own ``-LogCmds=`` no other token may set one
    (UE applies every ``-LogCmds=`` it finds, a case-insensitive substring search; the last one wins)."""
    own = [flag for flag in system_table.current().card_flags if LOG_WORD in flag.lower()]
    wrong = positions(args, lambda t: LOG_WORD in t.lower() and t not in own) if own else []
    if wrong:
        raise CommandError(f"token {wrong[0]} must not change what Unreal logs")


def check_audio_flags(args: Sequence[str], audio: bool, first_zen: int) -> None:
    """FR-SA-4: the audio flags on an audio render only, each exactly once, before the Zen tokens."""
    found = positions(args, lambda t: isinstance(t, str) and t.split('=', 1)[0].lower() in AUDIO_NAMES)
    if not audio:
        if found:
            raise CommandError("only an audio job's render may carry the audio flags")
        return
    for flag in farm_defaults.AUDIO_FLAGS:
        name = flag.split('=', 1)[0].lower()
        hits = [i for i in found if args[i].split('=', 1)[0].lower() == name]
        if len(hits) != 1 or args[hits[0]] != flag or not hits[0] < first_zen:
            raise CommandError(f"an audio render must carry {flag} exactly once, before the Zen tokens")


def check_phase_flags(args: Sequence[str], phase: Optional[str], first_zen: int) -> None:
    """The network, plugin and crash report switches, the system's own switches and the adapter-steering rule
    always; with ``phase`` also the headless and card rules."""
    _check_network(args, first_zen)
    _check_network_cvars(args)
    _check_plugins(args, first_zen)
    _check_crash_reports(args, first_zen)
    _check_steering(args)
    _check_log_switch(args)
    _check_system(args, phase, first_zen)
    if phase is not None:
        _check_headless(args, phase, first_zen)
