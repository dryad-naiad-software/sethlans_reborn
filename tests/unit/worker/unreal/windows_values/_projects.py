# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A small engine and small projects on disk for the Windows-values tests (#755).

The engine files hold only what the tests need, with the values Unreal 5.8.4 ships."""
import json
from pathlib import Path

from sethlans_worker_agent.unreal_executor.windows_values import check, systems

WIN = f'[{systems.WINDOWS.target_settings}]\n'
LIN = f'[{systems.LINUX.target_settings}]\n'
RENDERER = '[/Script/Engine.RendererSettings]\n'
SM6 = WIN + '-D3D12TargetedShaderFormats=PCD3D_SM5\n+D3D12TargetedShaderFormats=PCD3D_SM6\n'
# what a plain project is given: the engine's own differences between the two systems
ENGINE_ONLY = {'r.VRS.EnableSoftware': '1', 'r.VRS.ContrastAdaptiveShading': '1', 'PlatformHeadroomDB': '-3',
               'AudioNumBuffersToEnqueue': '1', 'AudioNumSourceWorkers': '4'}
MODULES = 'Binaries/Linux/UnrealEditor.modules'

ENGINE_FILES = {
    'Config/BaseEngine.ini':
        WIN + '+D3D12TargetedShaderFormats=PCD3D_SM5\n+D3D11TargetedShaderFormats=PCD3D_SM5\nbTarget32Bit=false\n'
              'bEngineOnly=1\nbEnableDistanceFields=true\nRayTracingMode=Full\nCacheSizeKB=65536\nMaxSampleRate=48000\n'
              'AudioSampleRate=48000\nAudioCallbackBufferFrameSize=1024\nAudioNumBuffersToEnqueue=1\n'
              'AudioNumSourceWorkers=4\n' + LIN + '+TargetedRHIs=SF_VULKAN_SM5\nRayTracingMode=Full\n',
    'Config/Windows/BaseWindowsEngine.ini':
        '[Audio]\nPlatformHeadroomDB=-3\n[TextureStreaming]\nPoolSizeVRAMPercentage=70\n'
        '[SystemSettings]\nr.VRS.EnableSoftware=1\nr.VRS.ContrastAdaptiveShading=1\n',
    'Config/Linux/LinuxEngine.ini':
        '[Audio]\nPlatformHeadroomDB=0\n[TextureStreaming]\nPoolSizeVRAMPercentage=70\n',
    'Config/BaseDeviceProfiles.ini':
        '[Windows DeviceProfile]\nDeviceType=Windows\n+CVars=UI.SlateSDFText.RasterizationMode=Msdf\n'
        '[WindowsEditor DeviceProfile]\nDeviceType=WindowsEditor\n[Linux DeviceProfile]\nDeviceType=Linux\n',
}


def write(root, files):
    for rel, content in files.items():
        path = Path(root, *rel.split('/'))
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content if isinstance(content, str) else json.dumps(content), encoding='utf-8')


class World:
    """One engine and one project; ``project`` and ``engine`` add files to them."""

    def __init__(self, tmp_path):
        self.engine_root, self.folder = tmp_path / 'UE', tmp_path / 'P'
        self.uproject = self.folder / 'P.uproject'
        self.engine(ENGINE_FILES)
        self.project({'P.uproject': {}, 'Config/DefaultEngine.ini': SM6})

    def engine(self, files):
        write(self.engine_root / 'Engine', files)

    def project(self, files):
        write(self.folder, files)

    def check(self, engine_ini=None, **options):
        """``check_project``; ``engine_ini``: more text for the project's ``DefaultEngine.ini``."""
        if engine_ini is not None:
            self.project({'Config/DefaultEngine.ini': SM6 + engine_ini})
        return check.check_project(self.engine_root, self.uproject, **options)

    def passed(self, engine_ini=None):
        """``{key: value}`` of what is passed, beyond what every plain project is given."""
        found = {key: value for _section, key, value in self.check(engine_ini).entries}
        return {key: value for key, value in found.items() if ENGINE_ONLY.get(key) != value}
