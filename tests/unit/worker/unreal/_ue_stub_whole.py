# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The pieces of the stub ``unreal`` module (``_ue_stub``, which installs them) that a sound job's preparation needs
(#844): the asset registry, a sound with its loading behaviour, and saving a sound to a real file.

``world['packages']`` maps a package to ``(class name, [the packages it needs])``. ``world['files']`` maps a sound's
package to its file. ``save`` does to that file what UE 5.8.4 does (``SavePackageUtilities.cpp:293-303, 458-553``,
``FileManagerGeneric.cpp:276-281``): the old file is renamed, loses its write protection, which on Windows sets all
its attributes to "normal", and is deleted; a new file takes the name. ``world['save_fails']`` names packages.
"""
import ctypes
import os
import sys
import types

from tests.unit.worker.unreal._ue_stub_mrq import Struct

INHERITED, WHOLE, QUIET = 'INHERITED', 'FORCE_INLINE', 'NEVER'
ATTRIBUTE_NORMAL = 128


class Wave:
    """A ``SoundWave``. A change with a notice gives it a new number (``CompressedDataGuid``) and marks it as changed;
    one without does neither."""

    def __init__(self, package, behavior=INHERITED):
        self.package, self.behavior, self.number, self.changed = package, behavior, 1, False

    def get_editor_property(self, name):
        if name != 'loading_behavior':
            raise RuntimeError(f"Failed to find property '{name}'")
        return self.behavior

    def set_editor_property(self, name, value, notify_mode=None):
        self.get_editor_property(name)
        self.behavior = value
        if notify_mode != QUIET:
            self.number, self.changed = self.number + 1, True


def _clear_protection(path):
    if sys.platform == 'win32':
        assert ctypes.windll.kernel32.SetFileAttributesW(str(path), ATTRIBUTE_NORMAL)
    else:
        os.chmod(path, os.stat(path).st_mode | 0o200)


def save(world, wave, only_if_is_dirty):
    if wave.package in world.get('save_fails', ()):
        return False
    if only_if_is_dirty and not wave.changed:
        return True  # UE has nothing to do, and says so with True
    path = world['files'][wave.package]
    if not os.access(path, os.W_OK):
        return False
    old, new = f'{path}.old', f'{path}.new'
    with open(new, 'wb') as handle:
        handle.write(f'saved {wave.behavior}'.encode())
    os.rename(path, old)
    _clear_protection(old)
    os.unlink(old)
    os.rename(new, path)
    return True


class Registry:
    def __init__(self, world):
        self.world = world

    def search_all_assets(self, synchronous_search):
        self.world['searched'] = synchronous_search

    def wait_for_completion(self):
        pass

    def get_assets_by_package_name(self, package_name):
        known = self.world.get('packages', {}).get(package_name)
        return None if known is None else [Struct(asset_class_path=Struct(asset_name=known[0]))]

    def get_dependencies(self, package_name, dependency_options):
        self.world.setdefault('asked', []).append(package_name)
        known = self.world.get('packages', {}).get(package_name)
        return None if known is None else list(known[1])


def install(module, world):
    registry = Registry(world)
    module.AssetRegistryHelpers = types.SimpleNamespace(get_asset_registry=lambda: registry)
    module.AssetRegistryDependencyOptions = Struct
    module.SoundWaveLoadingBehavior = types.SimpleNamespace(FORCE_INLINE=WHOLE)
    module.PropertyAccessChangeNotifyMode = types.SimpleNamespace(NEVER=QUIET)
    return module
