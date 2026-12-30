# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#844: before a sound render every sound of the job is set to stay whole in memory, in the job's own working copy
(``sethlans_sound_search.py``, ``sethlans_whole_sounds.py``, through the prep script). The working copy here is a
real folder of hard links, and the stub's save does to a file what UE 5.8.4 does (``_ue_stub_whole.save``).
"""
import hashlib
import json
import os
import runpy
import sys
import time

import pytest

from sethlans_worker_agent.project_archive import fs_safe, integrity
from sethlans_worker_agent.project_archive.entry_record import CompleteRecord, SourceInfo
from sethlans_worker_agent.project_archive.safe_extract import FileRecord
from sethlans_worker_agent.unreal_executor import job_dir, sequence_prep, whole_sounds
from tests.unit.worker.unreal import _ue_stub as ue
from tests.unit.worker.unreal._ue_stub_whole import WHOLE, Wave
from tests.unit.worker.unreal.sequence._pieces import audio_params
from tests.unit.worker.unreal.ue_scripts.test_range_prep import CUTS, PRESET, SEQ, legacy
from tests.unit.worker.unreal.ue_scripts.test_range_prep import piece_params, run as run_pictures

MAP = '/Game/Maps/Main'
ACTORS = 'Content/__ExternalActors__/Maps/Main/3/AB/XYZ.uasset'
ACTOR = '/Game/__ExternalActors__/Maps/Main/3/AB/XYZ'
PLUGIN = 'Plugins/Set/Kit/Kit.uplugin'
WINDOWS = pytest.mark.skipif(sys.platform != 'win32', reason='only Windows shares attributes and refuses open files')


class Project:
    """An unpacked project (``tree``) and the job's working copy of it, whose files are links to it."""

    def __init__(self, root, packages, files=()):
        self.root, self.tree, self.work = root, root / 'entry' / 'tree', root / 'work'
        self.packages = packages
        self.sounds = {name: self._path(name) for name, (cls, _needs) in packages.items() if cls == 'SoundWave'}
        for rel in [*files, *(path for path in self.sounds.values() if path)]:
            self.add(rel)

    @staticmethod
    def _path(package):
        mount, rest = package[1:].split('/', 1)
        return {'Game': f'Content/{rest}.uasset', 'Kit': f'Plugins/Set/Kit/Content/{rest}.uasset'}.get(mount)

    def add(self, rel):
        for base in (self.tree, self.work):
            (base / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.tree / rel).write_bytes(b'as sent ' + rel.encode())
        os.link(self.tree / rel, self.work / rel)

    def world(self, **more):
        assets = {PRESET: legacy(), SEQ: ue.Sequence(0, 1000, [CUTS], rate=24)}
        assets.update({name: Wave(name) for name in self.sounds})
        files = {name: self.work / path for name, path in self.sounds.items() if path}
        return {'assets': assets, 'packages': self.packages, 'files': files, **more}

    def record(self):
        """What the worker wrote down when it unpacked the project (``CompleteRecord``)."""
        rows = []
        for path in sorted(p for p in self.tree.rglob('*') if p.is_file()):
            st = fs_safe.lstat(path)
            rows.append(FileRecord(path.relative_to(self.tree).as_posix(), st.st_size, st.st_mtime_ns,
                                   hashlib.sha256(path.read_bytes()).hexdigest(), fs_safe.file_attrs(st)))
        dirs = tuple(p.relative_to(self.tree).as_posix() for p in self.tree.rglob('*') if p.is_dir())
        return CompleteRecord('a' * 64, SourceInfo('x', 1, 1), tuple(rows), dirs, 1)

    def bytes_of(self, package):
        return (self.work / self.sounds[package]).read_bytes()


def run(project, monkeypatch, change=None, min_free=0, **more):
    world = project.world(**more)
    module = ue.make_unreal(world)
    if change is not None:
        change(module)
    monkeypatch.setitem(sys.modules, 'unreal', module)
    result = project.root / 'result.json'
    data = sequence_prep.audio_params(audio_params(), 'out', str(result), str(job_dir.SCRIPTS_SOURCE), project.work)
    data['min_free_bytes'] = min_free
    (project.root / 'params.json').write_text(json.dumps(data), encoding='utf-8')
    monkeypatch.setenv('SETHLANS_UE_JOB_PARAMS', str(project.root / 'params.json'))
    try:
        runpy.run_path(str(job_dir.SCRIPTS_SOURCE / job_dir.PREP_SCRIPT), run_name='sethlans_prep')
    except Exception:  # the script writes why, then raises it again
        pass
    return json.loads(result.read_text(encoding='utf-8')), world


def two_sounds(tmp_path):
    return Project(tmp_path, {SEQ: ('LevelSequence', ['/Game/A/Music', '/Game/A/Voice']),
                              '/Game/A/Music': ('SoundWave', []), '/Game/A/Voice': ('SoundWave', []),
                              MAP: ('World', [])})


class TestTheUnpackedProjectStaysAsItWas:

    def test_the_sound_is_saved_whole_in_the_working_copy_only(self, tmp_path, monkeypatch):
        project = two_sounds(tmp_path)
        record = project.record()
        result, world = run(project, monkeypatch)
        found = whole_sounds.read(result)
        assert (found.changed, found.left, found.incomplete) == (2, (), False), result
        assert {project.bytes_of(name) for name in project.sounds} == {b'saved FORCE_INLINE'}
        assert integrity.rehash_mismatches(tmp_path / 'entry', record) == []
        assert not list(project.work.rglob('sethlans.tmp'))
        assert {world['assets'][name].number for name in project.sounds} == {1}  # else UE prepares it again in every job

    @WINDOWS
    def test_a_save_over_the_link_itself_would_condemn_the_project(self, tmp_path, monkeypatch):
        """The fault that the own copy avoids: Unreal's save changes the attributes all names of a file share."""
        project = two_sounds(tmp_path)
        record = project.record()
        monkeypatch.setattr(os, 'replace', lambda source, target: os.unlink(source))  # the link stays
        real = os.stat
        monkeypatch.setattr(os, 'stat', lambda path, **kw: _one_name(real(path, **kw)))
        run(project, monkeypatch)
        monkeypatch.undo()
        assert integrity.rehash_mismatches(tmp_path / 'entry', record) == sorted(project.sounds[n] for n in project.sounds)

    @WINDOWS
    def test_an_open_file_keeps_its_link_and_is_named(self, tmp_path, monkeypatch):
        project = two_sounds(tmp_path)
        record = project.record()
        with open(project.work / project.sounds['/Game/A/Music'], 'rb'):
            result, _world = run(project, monkeypatch)
        found = whole_sounds.read(result)
        assert (found.changed, found.left) == (1, (('Music', 'copy'),))
        assert integrity.rehash_mismatches(tmp_path / 'entry', record) == []
        assert not list(project.work.rglob('sethlans.tmp'))

    def test_a_write_protected_original_stays_as_it_is(self, tmp_path, monkeypatch):
        """Windows replaces no protected file, and to clear the protection would clear it on every name: a warning."""
        project = two_sounds(tmp_path)
        original = project.tree / project.sounds['/Game/A/Music']
        os.chmod(original, 0o444)
        record = project.record()
        try:
            found = whole_sounds.read(run(project, monkeypatch)[0])
            assert found.left == ((('Music', 'copy'),) if sys.platform == 'win32' else ())
            assert not original.stat().st_mode & 0o200
            assert integrity.rehash_mismatches(tmp_path / 'entry', record) == []
        finally:
            os.chmod(original, 0o644)

    def test_a_working_copy_of_real_copies_needs_no_second_one(self, tmp_path, monkeypatch):
        project = two_sounds(tmp_path)
        for path in project.sounds.values():
            (project.tree / path).unlink()  # now each file has one name
        monkeypatch.setattr(os, 'replace', None)  # not needed
        assert whole_sounds.read(run(project, monkeypatch)[0]).changed == 2


def _one_name(st):
    class One:
        st_nlink = 1

        def __getattr__(self, name):
            return getattr(st, name)
    return One()


class TestSearch:

    def _found(self, tmp_path, monkeypatch, packages, files=(), **more):
        project = Project(tmp_path, packages, files)
        result, world = run(project, monkeypatch, **more)
        kept = [name for name, asset in world['assets'].items() if isinstance(asset, Wave) and asset.behavior == WHOLE]
        return whole_sounds.read(result), sorted(kept), world

    def test_through_a_cue_a_nested_sequence_and_a_project_plugin(self, tmp_path, monkeypatch):
        packages = {SEQ: ('LevelSequence', ['/Game/Seq/Shot', '/Kit/Cue']),
                    '/Game/Seq/Shot': ('LevelSequence', ['/Game/A/Cue', SEQ]),
                    '/Game/A/Cue': ('SoundCue', ['/Game/A/Step', '/Script/Engine']), '/Game/A/Step': ('SoundWave', []),
                    '/Kit/Cue': ('MetaSoundSource', ['/Game/A/Deep', '/Kit/Hum']), '/Game/A/Deep': ('SoundWave', []),
                    '/Kit/Hum': ('SoundWave', [])}
        found, kept, world = self._found(tmp_path, monkeypatch, packages, [PLUGIN])
        assert kept == ['/Game/A/Deep', '/Game/A/Step', '/Kit/Hum'] and found.changed == 3 and not found.left
        assert '/Script/Engine' not in world['asked']

    def test_actors_kept_as_files_of_the_map_and_of_a_sub_level(self, tmp_path, monkeypatch):
        """The level does not name them; without them the sound of a placed actor would be missed."""
        below, other = '/Game/Maps/Below', 'Content/__ExternalObjects__/Maps/Below/7/Q.uasset'
        packages = {SEQ: ('LevelSequence', []), MAP: ('World', [below]), below: ('World', []),
                    ACTOR: ('Actor', ['/Game/A/Bird']), '/Game/A/Bird': ('SoundWave', []),
                    '/Game/__ExternalObjects__/Maps/Below/7/Q': ('Actor', ['/Game/A/Rain']), '/Game/A/Rain': ('SoundWave', [])}
        found, kept, _world = self._found(tmp_path, monkeypatch, packages, [ACTORS, other])
        assert kept == ['/Game/A/Bird', '/Game/A/Rain'] and not found.incomplete

    def test_an_actor_file_unreal_does_not_know_makes_the_search_incomplete(self, tmp_path, monkeypatch):
        found, _kept, _world = self._found(tmp_path, monkeypatch, {MAP: ('World', [])}, [ACTORS])
        assert found.incomplete

    def test_a_sound_of_the_engine_is_named_and_nothing_behind_the_engine_is_followed(self, tmp_path, monkeypatch):
        packages = {SEQ: ('LevelSequence', ['/Engine/Noise', '/Engine/Cube', '/Other/Bell']),
                    '/Engine/Noise': ('SoundWave', []),
                    '/Engine/Cube': ('StaticMesh', ['/Engine/Behind']), '/Other/Bell': ('SoundWave', [])}
        found, kept, world = self._found(tmp_path, monkeypatch, packages)
        assert kept == [] and found.left == (('Noise', 'outside'), ('Bell', 'outside'))
        assert not {'/Engine/Behind', '/Engine/Cube'} & set(world['asked'])

    def test_a_file_that_is_a_link_out_of_the_project_is_never_written(self, tmp_path, monkeypatch):
        project = Project(tmp_path, {SEQ: ('LevelSequence', ['/Game/A/Music']), '/Game/A/Music': ('SoundWave', [])})
        path, away = project.work / project.sounds['/Game/A/Music'], tmp_path / 'away.uasset'
        away.write_bytes(b'not ours')
        path.unlink()
        try:
            path.symlink_to(away)
        except OSError:
            pytest.skip('this account may not make symbolic links')
        found = whole_sounds.read(run(project, monkeypatch)[0])
        assert found.left == (('Music', 'outside'),) and away.read_bytes() == b'not ours'

    def test_the_sequences_own_sounds_come_first(self, tmp_path, monkeypatch):
        packages = {SEQ: ('LevelSequence', ['/Game/A/Own']), MAP: ('World', ['/Game/A/Level']),
                    '/Game/A/Own': ('SoundWave', []), '/Game/A/Level': ('SoundWave', [])}
        world = self._found(tmp_path, monkeypatch, packages)[2]
        assert world['order'][:2] == ['/Game/A/Own', '/Game/A/Level']


class TestOrder:

    def test_the_sounds_come_before_the_preset_and_the_sequence_load(self, tmp_path, monkeypatch):
        """Loading the sequence opens its sounds, and Windows does not replace an open file."""
        order = run(two_sounds(tmp_path), monkeypatch)[1]['order']
        assert order == ['/Game/A/Music', '/Game/A/Voice', PRESET, SEQ]

    def test_a_picture_job_leaves_the_sounds_alone(self, tmp_path, monkeypatch):
        result, _error, world = run_pictures(tmp_path, monkeypatch, legacy(), piece_params())
        assert result['ok'] is True and 'whole_sounds' not in result and 'asked' not in world


class TestWhatFails:

    @pytest.mark.parametrize('owner,name', [
        ('SoundWaveLoadingBehavior', 'FORCE_INLINE'), ('PropertyAccessChangeNotifyMode', 'NEVER'),
        (None, 'AssetRegistryDependencyOptions'), ('EditorAssetLibrary', 'save_loaded_asset')])
    def test_a_missing_name_fails_the_job_by_name(self, tmp_path, monkeypatch, owner, name):
        result, _world = run(two_sounds(tmp_path), monkeypatch,
                             change=lambda module: delattr(getattr(module, owner) if owner else module, name))
        assert result['ok'] is False and f'no {name}' in result['error']

    def test_a_missing_property_fails_the_job_by_name(self, tmp_path, monkeypatch):
        def gone(self, name):
            raise RuntimeError(name)
        monkeypatch.setattr(Wave, 'get_editor_property', gone)
        result, _world = run(two_sounds(tmp_path), monkeypatch)
        assert result['ok'] is False and 'no property loading_behavior on Wave' in result['error']

    def test_one_sound_that_is_not_saved_is_named_and_the_others_go_on(self, tmp_path, monkeypatch):
        result, _world = run(two_sounds(tmp_path), monkeypatch, save_fails=['/Game/A/Music'])
        found = whole_sounds.read(result)
        assert result['ok'] is True and (found.changed, found.left) == (1, (('Music', 'save'),))

    def test_a_spare_file_that_cannot_be_removed_costs_only_a_warning(self, tmp_path, monkeypatch):
        """Another program holds the sound and the copy, as a virus scanner does."""
        def held(*_args):
            raise PermissionError
        project = two_sounds(tmp_path)
        monkeypatch.setattr(os, 'replace', held)
        with monkeypatch.context() as patch:
            patch.setattr(os, 'unlink', held)
            result, _world = run(project, patch)
        assert result['ok'] is True and whole_sounds.read(result).left == (('Music', 'copy'), ('Voice', 'copy'))
        assert project.bytes_of('/Game/A/Music').startswith(b'as sent')

    def test_the_projects_own_are_named_before_the_engines(self, tmp_path, monkeypatch):
        packages = {SEQ: ('LevelSequence', ['/Engine/Noise', '/Game/A/Music']), '/Engine/Noise': ('SoundWave', []),
                    '/Game/A/Music': ('SoundWave', [])}
        result, _world = run(Project(tmp_path, packages), monkeypatch, save_fails=['/Game/A/Music'])
        assert whole_sounds.read(result).left == (('Music', 'save'), ('Noise', 'outside'))

    def test_too_little_disk_leaves_the_file_as_it_is(self, tmp_path, monkeypatch):
        project = two_sounds(tmp_path)
        found = whole_sounds.read(run(project, monkeypatch, min_free=1 << 60)[0])
        assert found.changed == 0 and {reason for _name, reason in found.left} == {'disk'}
        assert project.bytes_of('/Game/A/Music').startswith(b'as sent')


def test_time_over_leaves_the_rest_and_says_so(tmp_path, monkeypatch):
    real, calls = time.monotonic, []
    monkeypatch.setattr(time, 'monotonic', lambda: real() + (1000 if len(calls) > 3 else calls.append(1) or 0))
    found = whole_sounds.read(run(two_sounds(tmp_path), monkeypatch)[0])
    assert found.incomplete and found.changed == 0
