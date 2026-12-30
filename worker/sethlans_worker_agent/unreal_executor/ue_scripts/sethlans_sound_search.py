# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Finds every sound a sound job can play (#844).

Runs in UE 5.8's embedded Python, loaded by the prep script from one fixed
file (``importlib.util.spec_from_file_location``, never through
``sys.path``) in mode ``prepare_audio``. Data, not a worker module: it
imports only ``unreal``, ``os`` and ``time``.

``sounds(roots, project_dir, deadline)`` starts at the job's sequence and
map and follows what each package names, nearest first, so the sequence's own
sounds come before those of the level. The answer is ``(found, outside,
incomplete)``, ``found`` holding ``(package, its file)``. It follows every package but the
engine's own (``/Engine/``) and code (``/Script/``), the project's plugins
included: a Sound Cue there may lead to a sound.

A level can keep its actors as files of their own, which the level does
not name (``FPackagePath::GetExternalActorsFolderName``,
``ULevel::GetExternalActorsPath``: ``<mount>/__ExternalActors__/<level>/...``).
They are taken from the disk, for each level met.

A sound is one the worker may change when its file lies in the project folder:
the job's own working copy. Any other is only named (``outside``).
``incomplete`` says that something was not followed: the time was over, or
Unreal does not know an actor file. A name that a Blueprint puts together while
it plays is never found, and neither is the sound of an actor in an External
Data Layer of a Game Feature plugin: Unreal keeps those actor files below the
plugin (``ExternalDataLayerHelper.cpp:394-422``), and ``incomplete`` does not tell.
"""
import os
import time

import unreal

GAME = "/Game/"
NOT_FOLLOWED = "/Engine/"
CODE = "/Script/"
ASSET = ".uasset"
PLUGIN = ".uplugin"
EXTERNAL = ("__ExternalActors__", "__ExternalObjects__")


class SearchError(RuntimeError):
    """A search that cannot be made; the text is composed here: safe to report."""


def mounts(project_dir):
    """Where the project's own packages lie: ``{"/Game/": folder, "/<plugin>/": folder}``."""
    out = {GAME: os.path.join(project_dir, "Content")}
    for folder, below, files in os.walk(os.path.join(project_dir, "Plugins")):
        named = [name[:-len(PLUGIN)] for name in files if name.lower().endswith(PLUGIN)]
        if named:
            del below[:]  # a plugin holds no other plugin
            out.setdefault(f"/{named[0]}/", os.path.join(folder, "Content"))
    return out


def _split(package, places):
    """``(mount, rest)`` of a package of the project, else ``None``."""
    mount = next((mount for mount in places if package.startswith(mount)), None)
    return None if mount is None else (mount, package[len(mount):])


def file_of(package, project_dir, places):
    """The package's file inside the project folder, or ``None``: nothing outside it is ever written."""
    found = _split(package, places)
    if found is None:
        return None
    path = os.path.join(places[found[0]], *found[1].split("/")) + ASSET
    root = os.path.join(os.path.realpath(project_dir), "")
    return path if os.path.isfile(path) and os.path.realpath(path).startswith(root) else None


def actor_files(level, places):
    """The packages of the actors and other objects that ``level`` keeps as files of their own."""
    found, out = _split(level, places), []
    for name in EXTERNAL if found else ():
        top = os.path.join(places[found[0]], name)
        for folder, _below, files in os.walk(os.path.join(top, *found[1].split("/"))):
            inside = os.path.relpath(folder, top).replace(os.sep, "/")
            out += [f"{found[0]}{name}/{inside}/{file[:-len(ASSET)]}" for file in files if file.endswith(ASSET)]
    return sorted(out)


def _classes(registry, package):
    return {str(data.asset_class_path.asset_name) for data in registry.get_assets_by_package_name(package) or ()}


def sounds(roots, project_dir, deadline):
    registry, options = unreal.AssetRegistryHelpers.get_asset_registry(), unreal.AssetRegistryDependencyOptions()
    places = mounts(project_dir)
    waiting, seen = list(roots), set(roots)
    inside, outside, incomplete, actors = [], [], False, set()
    for package in waiting:  # it grows while it is read
        if time.monotonic() > deadline:
            incomplete = True
            break
        classes = _classes(registry, package)
        if "SoundWave" in classes:
            path = file_of(package, project_dir, places)
            if path is None:
                outside.append(package)
            else:
                inside.append((package, path))
        incomplete = incomplete or (package in actors and not classes)
        needed = [] if package.startswith(NOT_FOLLOWED) else [
            str(name) for name in registry.get_dependencies(package, options) or ()]
        if "World" in classes:
            own = actor_files(package, places)
            actors.update(own)
            needed += own
        for name in needed:
            if name not in seen and not name.startswith(CODE):
                seen.add(name)
                waiting.append(name)
    return inside, outside, incomplete
