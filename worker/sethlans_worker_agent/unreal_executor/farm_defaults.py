# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Farm defaults for Unreal launches (Unreal foundation FR-UE-4).

Data only. ``FARM_DEFAULTS_VERSION`` is bumped whenever a value here
changes the rendered result, which invalidates every warm-up marker
(FR-UE-9).

``Constraints.NewEvaluation=1`` and the two pool CVars are A-COM project
settings, not farm defaults: ``-DPCVars`` applies at ``SetByDeviceProfile``
priority, above a project's own ``DefaultEngine.ini [SystemSettings]``, so
a farm value would override other projects' own settings.
"""

FARM_DEFAULTS_VERSION = 2

# MRQ advances game time by 1/(fps x temporal samples).
FARM_CVARS = {"gc.TimeBetweenPurgingPendingKillObjects": "4"}
# The top precedence tier (FR-UE-5); empty in phase 1.
FARM_CRITICAL_CVARS: dict = {}

# Audio-only jobs only (sequence rendering FR-SA-4): the farm tier of their CVars and their render flags.
AUDIO_CVARS = {"au.NeverMuteNonRealtimeAudioDevices": "1", "au.NeverDisableSubmixes": "1"}
# MRG drops this many frames at the beginning of the sound and, for the same number, lets the mixer run on at the end
# (MovieGraphDefaultAudioRenderer.cpp:30-37, 101-153; #834). With enough lead-in the drop only takes lead-in, so both ends
# are complete. Without it, 0 keeps the beginning; the mixer's delay is then missing at the end. Set above a project's own
# value (``cvars.critical_tier``). Movie Render Queue never reads it (MoviePipelineAudioRendering.cpp).
SOUND_START_CVAR = "MovieRenderPipeline.AudioLatencyCompensationFrames"
SOUND_START_FRAMES = 7          # Unreal's own value, and the shortest lead-in that it fits in
AUDIO_FLAGS = ["-deterministicaudio", "-audiomixer", "-AudioCallbackBufferFrameSize=32",
               "-AudioNumBuffersToEnqueue=2"]
# The render of an audio job: Unreal names a sound that was not loaded when it should start (AudioStreamingCache.cpp:613,
# Verbose; #844). As an engine setting, because Linux allows no second -LogCmds= (LogSuppressionInterface.cpp:507-515).
AUDIO_ENGINE_SETTINGS = (("Core.Log", "LogAudioStreamCaching", "Verbose"),)

# bench.ps1's ``-ini:Input:`` token, verbatim (keeps a farm render from
# capturing or locking the mouse on a shared workstation).
INI_INPUT_OVERRIDE = ("-ini:Input:[/Script/Engine.InputSettings]:bCaptureMouseOnLaunch=False,"
                      "[/Script/Engine.InputSettings]:DefaultViewportMouseCaptureMode=NoCapture,"
                      "[/Script/Engine.InputSettings]:DefaultViewportMouseLockMode=DoNotLock")

RENDER_FLAGS = ("-windowed", "-resx=1280", "-resy=720", "-unattended", "-nosplash",
                "-NoLoadingScreen", "-log", INI_INPUT_OVERRIDE)

# Every UE launch that can open a window (the warm-up editor session and the
# -game render, pilot included) runs headless on every platform, like Blender's
# -b: on Windows -RenderOffscreen selects the null platform application
# (WindowsPlatformApplicationMisc.cpp:173-176) and a swap-chain-less D3D12
# viewport (WindowsD3D12Viewport.cpp:34), while Slate still draws every window
# off screen (SlateApplication.cpp:1249, 1513). The prep commandlet creates no
# Slate application at all (LaunchEngineLoop.cpp:3108) and does not take it.
HEADLESS_FLAGS = ("-RenderOffscreen",)
HEADLESS_PHASES = frozenset({"warmup", "render"})

# Every UE launch: no UdpMessaging bridge (#233). The editor starts it by
# default (UdpMessagingModule.cpp:323-327) on UDP 0.0.0.0:6666 + an ephemeral
# port; -UDPMESSAGING_TRANSPORT_ENABLE=0 (:628) clears EnableTransport, so
# RestartServices (:340-351) never calls InitializeBridge. (TraceLog's TCP
# control listener on 0.0.0.0:1985 has no switch in 5.8.4; see the #233 notes.)
#
# Farm launches start no remote control or project sync servers either; a
# project without these plugins ignores the switches:
# - Remote Control: with -RCWebControlDisable its module returns before its
#   settings hook, console commands and servers (WebRemoteControl.cpp:334).
# - Storm Sync: -NoStormSyncServerAutoStart (StormSyncTransportServerModule.cpp:24-26).
NETWORK_FLAGS = ("-UDPMESSAGING_TRANSPORT_ENABLE=0", "-RCWebControlDisable", "-NoStormSyncServerAutoStart")
# - Remote Control Web Interface has a CVar only, read once when its module
#   starts (RCWebInterface.cpp:54). -DPCVars is applied before any module of
#   the Default loading phase (LaunchEngineLoop.cpp:2857, 4682), and the value
#   is kept for a CVar registered later (ConsoleManager.cpp:3328-3345).
# command.dpcvars_token adds these to every launch, above a project's own
# value. They are not in FARM_CVARS: without the plugin the CVar reads back
# empty, which the check of the farm CVars would take for an override and
# fail the job; and they change no picture, so no warm-up key holds them.
NETWORK_CVARS = {"RCWebInterface.AutoStart": "0"}

# Every UE launch (UP-MW-1): plugins a farm launch never loads. The Sethlans
# editor plugin is for artists; installed engine-wide it would load its editor
# module in farm launches too (commandlets included), enable its dependencies,
# and a missing or incompatible binary would end the launch. Command-line
# plugins are configured before the project's and the enabled-by-default ones,
# and a disabled plugin that is not installed is skipped. The engine reads only
# the first "DisablePlugins=" in its command line (PluginManager.cpp:1587 and
# :1477, FParse::Value), found case-insensitively after any non-alphanumeric
# character (CString.h:723-726, Strifind), so the worker emits exactly one
# such token; a further plugin joins it, comma-separated.
DISABLED_PLUGINS = ("SethlansUnreal",)
PLUGIN_FLAGS = ("-DisablePlugins=" + ",".join(DISABLED_PLUGINS),)

# Every UE launch: UE's automatic crash reports are off (#730); only a crash
# before UE has read its settings can still be reported. With -unattended UE
# sends one without asking, unless this editor setting is False; then it
# neither writes the report nor hands it to its CrashReportClient (Windows
# WindowsPlatformCrashContext.cpp:783, 817-827, 992, 1013-1016; Linux
# UnixPlatformCrashContext.cpp:788, 813; macOS MacPlatformMisc.cpp:2422, 2442).
# Without the setting the engine sends (BaseEditorSettings.ini:11). It is read
# from EditorSettings, which every editor binary loads, commandlets and -game
# included (ConfigCacheIni.cpp:6638-6652). A command-line -ini: value is applied
# after the engine's, the project's, the plugins' and the user's files
# (ConfigContext.cpp:1368-1375; ConfigCacheIni.cpp:3645-3656), so no project
# file turns it on again, and the worker writes no settings file. The same
# setting starts zenserver with --no-sentry (ZenServerInterface.cpp:1573,
# 2081-2084). The gap at the start, on Windows: while UE has no config object
# (GConfig is null) a marker file decides, and with no marker the report is
# sent (WindowsPlatformCrashContext.cpp:759, 794-804). From then until
# EditorSettings is loaded UE uses its default, which is to send; that is
# short, but on every start. UE writes the empty marker itself, for the whole
# computer, on any launch with the setting off, and never removes it
# (GenericPlatformCrashContext.cpp:812-816): the worker leaves it alone.
# The log is not affected: UE writes the critical error and the call stack to
# -abslog itself (WindowsErrorOutputDevice.cpp:117).
CRASH_REPORT_FLAGS = ("-ini:EditorSettings:[/Script/UnrealEd.CrashReportsPrivacySettings]:"
                      "bSendUnattendedBugReports=False",)
