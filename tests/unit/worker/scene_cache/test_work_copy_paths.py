# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene work copy's Windows path rule and copy rule (Blender scenes SC-WK-3 step 5; test 14b;
Blender review B1 and m4).

The platform flag is stubbed, so every case runs on every OS. Paths are sized from the real work-copy
root, so "259" and "260" are the real absolute lengths Blender would be given.
"""
import os

import pytest

from sethlans_worker_agent.project_archive import fs_safe, working_copy, working_tree
from sethlans_worker_agent.project_archive.layout import CacheLayout
from sethlans_worker_agent.project_archive.ledger import NullReservation
from sethlans_worker_agent.scene_cache.acquire import error_message
from shared import owner_only_acl

SHA = 'ab' * 32
JOB = 7
LEAF = 'scene.blend'


@pytest.fixture
def world(tmp_path):
    """A scene cache layout and a source tree; long paths are removed with the long-path-safe delete."""
    root = tmp_path / 'c'
    owner_only_acl.create_owner_only_dir(root)
    layout = CacheLayout(root, name='Scene cache')
    layout.ensure_children()
    tree = tmp_path / 't' / 'tree'
    tree.mkdir(parents=True)
    yield layout, tree
    fs_safe.remove_tree(tmp_path / 't')
    fs_safe.remove_tree(root)


def _rel(length: int, leaf: str = LEAF) -> str:
    """A relative path of exactly ``length`` characters: 100-character folders, then ``leaf``."""
    remaining, parts = length - len(leaf), []
    while remaining > 0:
        take = min(100, remaining - 1)
        if remaining - (take + 1) == 1:
            take -= 1
        parts.append('a' * take)
        remaining -= take + 1
    assert remaining == 0
    return '/'.join(parts + [leaf]) if parts else leaf


def _sized(layout, total: int, leaf: str = LEAF) -> str:
    """The relative path whose work-copy path is ``total`` characters long."""
    base = len(os.path.abspath(layout.w / working_tree.work_name(SHA, JOB))) + 1
    rel = _rel(total - base, leaf)
    assert base + len(rel) == total
    return rel


def _put(tree, rel, data=b'BLENDER'):
    path = tree.joinpath(*rel.split('/'))
    os.makedirs(fs_safe.long_path(path.parent), exist_ok=True)
    with open(fs_safe.long_path(path), 'wb') as handle:
        handle.write(data)


def _build(layout, tree, links):
    def link(src, dst):
        links.append(dst)
        os.link(src, dst)
    return working_tree.materialize_tree(layout, tree, sha256=SHA, job_id=JOB,
                                         reserve=lambda _n: NullReservation(), link=link)


def test_a_longest_path_of_259_builds_the_work_copy(world, monkeypatch):
    """B1, test 14b: 259 characters is within Blender's limit on Windows."""
    layout, tree = world
    monkeypatch.setattr(working_tree, 'ON_WINDOWS', True)
    rel = _sized(layout, 259)
    _put(tree, rel)
    links = []

    work = _build(layout, tree, links)

    assert len(links) == 1 and os.path.isfile(fs_safe.long_path(work.root.joinpath(*rel.split('/'))))
    assert working_tree.remove_tree_copy(work, layout)


@pytest.mark.parametrize('long_paths_on', [False, True], ids=['long-paths-off', 'long-paths-on'])
def test_260_refuses_the_work_copy_even_with_long_paths_on(world, monkeypatch, long_paths_on):
    """B1, test 14b, AC-13: 260 characters refuses the copy with the SC-WK-5 text; nothing is linked;
    never waived, not even when Windows reports LongPathsEnabled."""
    layout, tree = world
    monkeypatch.setattr(working_tree, 'ON_WINDOWS', True)
    monkeypatch.setattr(working_copy, 'long_paths_enabled', lambda: long_paths_on)
    rel = _sized(layout, 260)
    _put(tree, rel)
    _put(tree, 'short.png')
    links = []

    with pytest.raises(working_tree.ScenePathTooLongError) as caught:
        _build(layout, tree, links)

    expected = f"Scene path too long for Blender on Windows (260 characters, limit 259): {rel[:200]}"
    assert str(caught.value) == expected and error_message(caught.value) == expected
    assert links == [] and list(layout.w.iterdir()) == []
    assert str(layout.root) not in expected  # the zip-relative path only (SC-WK-5)


def test_a_blend_folder_alone_at_260_refuses_the_work_copy(world, monkeypatch):
    """B1, test 14b: folders count too (Blender's cwd is the .blend's folder)."""
    layout, tree = world
    monkeypatch.setattr(working_tree, 'ON_WINDOWS', True)
    folder = _sized(layout, 260, leaf='f')
    os.makedirs(fs_safe.long_path(tree.joinpath(*folder.split('/'))))
    _put(tree, LEAF)

    with pytest.raises(working_tree.ScenePathTooLongError, match=r'\(260 characters, limit 259\)'):
        _build(layout, tree, [])


def test_no_length_check_off_windows(world, monkeypatch):
    """B1, test 14b: the rule is Windows-only."""
    layout, tree = world
    monkeypatch.setattr(working_tree, 'ON_WINDOWS', False)
    rel = _sized(layout, 300)
    _put(tree, rel)

    work = _build(layout, tree, [])

    assert os.path.isfile(fs_safe.long_path(work.root.joinpath(*rel.split('/'))))
    assert working_tree.remove_tree_copy(work, layout)


@pytest.mark.parametrize('rel, copied', [
    ('shaders/toon.oso', True), ('shaders/TOON.OSO', True), ('shaders/toon.osl', False),
    ('blendcache_main/x_000001_00.bphys', True), ('cache_fluid_1a2b/data/f.vdb', True),
    ('fluid_renamed/data/f.vdb', False),
], ids=['oso', 'oso-upper', 'osl-linked', 'point-cache', 'fluid-default', 'fluid-renamed-known-limit'])
def test_copy_rule_covers_compiled_osl_shaders(rel, copied):
    """Blender m4: Cycles rewrites a stale ``.oso`` next to its ``.osl``, so it is copied, not linked;
    a renamed fluid cache folder is the documented known limit (linked)."""
    assert working_tree.is_blender_cache(rel) is copied
