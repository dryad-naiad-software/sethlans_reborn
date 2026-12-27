# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Engine plugins that exist on Windows only and change no picture and no sound (#755, UL-PIC-5).

A closed list for Unreal 5.8.4, sorted by what each plugin is for; some of
Epic's own project templates turn one on. Unreal starts without a plugin that
is there but not for this system. A name that is not here refuses the
project; a new engine version needs a new look.
"""
_INPUT = ('RawInput', 'WinDualShock', 'GameInput', 'GameInputWindows', 'MIDIDevice', 'HPMotionController',
          'WinVirtualKeyboard', 'GDKVirtualKeyboard')
_ONLINE = ('GDKNetDriver', 'GDKPackageChunkInstall', 'GDKPlatformDLC', 'MSGameOSSSelector', 'MSGameStore',
           'MSGamingRuntime', 'OnlineSubsystemGDK', 'OnlineSubsystemFacebook', 'OnlineServicesXbl', 'PlayFabParty',
           'SocketSubsystemEOS', 'SocketSubsystemSteamIP', 'EOSVoiceChat', 'WebAuth', 'NetworkServiceDiscovery')
_LIVE = ('LiveLinkOpenVR', 'LiveLinkXR', 'LiveLinkVRPN', 'LiveLinkInputDevice', 'RemoteControlProtocolMIDI',
         'VirtualScouting', 'XRCreativeFramework', 'XRScribe')
_EDITOR_AND_SYSTEM = ('DatasmithC4DImporter', 'PanoramicCapture', 'ICVFXTesting', 'GPULightmass',
                      'DummyMeshReconstructor', 'PlainProps', 'PlainPropsEngine', 'PlainPropsUObject', 'SecuritySandbox',
                      'WebBrowserNativeProxy', 'PreLoadScreenMoviePlayer', 'GeForceNOWWrapper', 'Reflex', 'AMFCodecs',
                      'WMFCodecs')
NAMES = frozenset(name.lower() for name in _INPUT + _ONLINE + _LIVE + _EDITOR_AND_SYSTEM)
