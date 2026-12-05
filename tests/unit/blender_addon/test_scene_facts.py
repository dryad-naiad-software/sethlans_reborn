# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene facts' Blender-free rules: the OptiX denoiser, the compositor tree,
and the file lists' sorting (BA-PF-3, BA-PF-4).
"""
import os
from types import SimpleNamespace

import pytest

from blender_addon.sethlans.glue import scene_facts, scene_files

from . import _bpy_fakes as F


class _Cycles(dict):
    """``scene.cycles``: ``denoiser`` reads as Blender shows it, ``get`` gives the stored value."""

    def __init__(self, shown, stored=None):
        super().__init__({} if stored is None else {'denoiser': stored})
        self.denoiser = shown


@pytest.mark.parametrize("shown, stored, expected", [
    ('OPTIX', 2, 'OPTIX'),
    ('', 2, 'OPTIX'),  # no OptiX device on this computer: the stored OptiX reads back as ''
    ('OPENIMAGEDENOISE', 4, 'OPENIMAGEDENOISE'),
    ('OPENIMAGEDENOISE', None, 'OPENIMAGEDENOISE'),  # never set: Blender's default
])
def test_optix_denoiser_found_where_cycles_lists_no_optix(shown, stored, expected):
    """BA-PF-3 PF-W10: a stored OptiX denoiser is found even when Cycles sees no OptiX device."""
    assert scene_facts.denoiser(_Cycles(shown, stored)) == expected


def _node(bl_idname, tree=None):
    return SimpleNamespace(bl_idname=bl_idname, type='GROUP' if tree is not None else 'OTHER', node_tree=tree)


def _tree(name, nodes):
    tree = SimpleNamespace(name=name, nodes=nodes)
    tree.as_pointer = lambda: id(tree)
    return tree


@pytest.mark.parametrize("version, nested, expected", [
    ((4, 2, 23), False, True), ((5, 3, 0), True, True), ((5, 3, 0), None, False),
])
def test_file_output_node_in_the_compositor(version, nested, expected):
    """BA-PF-3 PF-W5: the File Output node is found in 4.x's node_tree, 5.x's compositing group, and node groups."""
    output = _node(scene_facts.FILE_OUTPUT_NODE)
    group = _tree("Group", [output])
    nodes = [] if nested is None else [_node('CompositorNodeGroup', group)] if nested else [output]
    tree = _tree("Compositing", nodes)
    scene = SimpleNamespace(node_tree=tree) if version < (5, 0, 0) else SimpleNamespace(compositing_node_group=tree)
    assert scene_facts.has_file_output(scene_facts.compositor_tree(scene, version)) is expected


def _image(path, source='FILE', lib=None, packed=False):
    return SimpleNamespace(filepath=path, source=source, library=lib, tiles=[],
                           packed_file=object() if packed else None, packed_files=[1] if packed else [])


def test_file_lists_sort_by_what_packing_does(tmp_path):
    """BA-PF-4: packed and built-in items skipped; an absolute path says so (BA-ZIP-2: also a linked file whose
    library is stored by an absolute path); linked files and caches sorted."""
    blend = tmp_path / "shot" / "shot.blend"
    F.filled(blend.parent, "tex/a.png", "seq/f_0001.png", "ext/x.bphys")
    absolute = str(F.filled(tmp_path / "elsewhere", "b.png") / "b.png")
    lib = F.library(tmp_path / "lib")
    F.filled(tmp_path / "lib", "lib.blend", "wood.png")
    images = [_image("//tex/a.png"), _image("//tex/packed.png", packed=True), _image(absolute, 'SEQUENCE'),
              _image("//wood.png", lib=lib), _image("//seq/f_0001.png", 'SEQUENCE')]
    fonts = [SimpleNamespace(filepath="<builtin>", library=None, packed_file=None)]
    cache = F.point_cache(external=True, filepath="//ext/")
    blend_data = F.data(blend, [F.obj(particle_caches=[cache])], images=images, fonts=fonts, libraries=[lib])
    missing, unpackable, packable = scene_files.file_lists(blend_data, F.abspath_for(blend_data), (4, 5, 17))
    assert missing == ()
    assert [(os.path.basename(os.path.normpath(i.path)), i.kind, i.reason) for i in unpackable] == [
        ("b.png", 'image', "image sequence; absolute path"),
        ("wood.png", 'linked', "used by linked file lib.blend; absolute path"),
        ("f_0001.png", 'image', "image sequence"),
        ("ext", 'cache', "disk cache"),
    ]
    assert [os.path.basename(i.path) for i in packable] == ["a.png", "lib.blend"]


def test_file_output_in_a_group_named_like_another_tree():
    """BA-PF-3 PF-W5 (Blender review): a group sharing another tree's name (a linked one, say) is still searched."""
    empty = _tree("Shared", [])
    linked = _tree("Shared", [_node(scene_facts.FILE_OUTPUT_NODE)])
    tree = _tree("Shared", [_node('CompositorNodeGroup', empty), _node('CompositorNodeGroup', linked)])
    assert scene_facts.has_file_output(tree) is True
