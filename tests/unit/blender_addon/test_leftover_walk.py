# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The packing child's leftovers, on stand-ins for ``bpy.data`` (BA-PK-1 step 3, BA-ZIP-2).

The stand-ins expose only names verified on real Blender: the data-block
names of ``_bpy_fakes``; ``Image.source``, ``packed_files``; ``MovieClip.source``;
``CacheFile.is_sequence``; ``Volume.is_sequence``; ``Scene.sequence_editor``;
``SequenceEditor.strips_all`` (4.4 and newer, probe on 4.5.17 and source v5.0.0)
and ``sequences_all`` (source v4.2.0, probe on 4.5.17); strip ``type``
(``IMAGE``, ``MOVIE``, ``SOUND``), ``ImageStrip.directory``, ``elements``,
``StripElement.filename``, ``MovieStrip.filepath``, ``SoundStrip.sound``.
Real Blender runs the walk in the in-Blender pack and zip cases.
"""
import os
from types import SimpleNamespace

import pytest

from blender_addon.sethlans.core import paths
from blender_addon.sethlans.glue import cache_walk, leftover_walk

from . import _bpy_fakes as F


def _block(filepath, library=None, packed=False, **values):
    return SimpleNamespace(filepath=filepath, library=library, packed_file=object() if packed else None,
                           packed_files=[], **values)


def _strip(kind, **values):
    return SimpleNamespace(type=kind, **values)


def _image_strip(directory, *names):
    return _strip('IMAGE', directory=directory, elements=[SimpleNamespace(filename=n) for n in names])


def _scene(strips, attr='strips_all'):
    return SimpleNamespace(name="Scene", library=None, rigidbody_world=None,
                           sequence_editor=SimpleNamespace(**{attr: list(strips)}))


@pytest.fixture
def blend(tmp_path):
    return tmp_path / "shot" / "shot.blend"


def _collect(blend_data, blend_paths=(), found=None):
    found = found or cache_walk.Walk()
    entries, truncated = leftover_walk.collect(blend_data, F.abspath_for(blend_data), list(blend_paths), found, (),
                                               paths)
    return {os.path.relpath(e.path, os.path.dirname(blend_data.filepath)).replace(os.sep, '/'):
            (e.kind, e.raw, e.library, e.sequence, e.tree) for e in entries}, truncated


def test_each_leftover_carries_its_stored_path_library_and_rule(blend, tmp_path):
    """BA-PK-1 step 3 / BA-ZIP-2: unpacked data-blocks are listed with the stored path, the library's stored path
    (kind 'linked'), the sequence rule (image or clip sequence: 'image'; volume or cache sequence: 'frame'; else one
    file) and normalized; packed, generated and built-in items are not; a volume sequence is although reported
    packed; sounds never (frame renders do not read them); a cache folder is taken whole; any other blend_paths
    path is 'other'."""
    lib = F.library(blend.parent, "lib/props.blend")
    lib.filepath = "//lib/props.blend"
    sound = _block("//audio/a.wav")
    blend_data = F.data(
        blend,
        images=[_block("//seq/./f_0001.png", source='SEQUENCE'), _block("//tex/a.png", source='FILE', packed=True),
                _block("//tex/wood.png", lib, source='FILE'), _block("//take.mp4", source='MOVIE'),
                _block("", source='GENERATED')],
        movieclips=[_block("//clip/c_001.png", source='SEQUENCE')],
        cache_files=[_block("//abc/c_0001.abc", is_sequence=True)],
        volumes=[_block("//vdb/v_0001.vdb", packed=True, is_sequence=True),
                 _block("//vdb/one.vdb", packed=True, is_sequence=False)],
        sounds=[sound], fonts=[_block("<builtin>")], scenes=[_scene([])])
    found = cache_walk.Walk()
    found.entries.append(cache_walk.Entry(str(blend.parent / "blendcache_shot"), 'cache', "disk cache", "Obj",
                                          raw="//blendcache_shot"))
    abspath = F.abspath_for(blend_data)
    listed, truncated = _collect(blend_data, [abspath("//audio/a.wav"), str(blend.parent / "odd" / "x.dat")], found)
    assert truncated is False
    assert listed == {
        "seq/f_0001.png": ('image', "//seq/./f_0001.png", '', 'image', False),
        "lib/tex/wood.png": ('linked', "//tex/wood.png", "//lib/props.blend", '', False),
        "take.mp4": ('image', "//take.mp4", '', '', False),
        "clip/c_001.png": ('movie', "//clip/c_001.png", '', 'image', False),
        "abc/c_0001.abc": ('cache', "//abc/c_0001.abc", '', 'frame', False),
        "vdb/v_0001.vdb": ('volume', "//vdb/v_0001.vdb", '', 'frame', False),
        "blendcache_shot": ('cache', "//blendcache_shot", '', '', True),
        "odd/x.dat": ('other', '', '', '', False),
    }


@pytest.mark.parametrize('attr', ['strips_all', 'sequences_all'])
def test_strips_numbered_sequence_is_one_entry(blend, attr):
    """BA-PK-1 step 3 / BA-ZIP-2: a sequencer image strip of one numbered sequence is one entry (its first element,
    rule 'image'), so a long strip cannot fill the 500-entry list; differently named images are one entry each; a
    movie strip is one file; a sound strip is skipped. Blender 4.4+ (strips_all) and 4.2 (sequences_all) alike."""
    strips = [_image_strip("//frames/", "f_0001.png", "f_0002.png", "f_0003.png"),
              _image_strip("//stills/", "a.png", "b.png"),
              _strip('MOVIE', filepath="//clips/m.mov"),
              _strip('SOUND', sound=SimpleNamespace(filepath="//audio/s.wav", library=None))]
    blend_data = F.data(blend, scenes=[_scene(strips, attr)])
    abspath = F.abspath_for(blend_data)
    listed, _cut = _collect(blend_data, [abspath("//frames/f_0002.png"), abspath("//audio/s.wav")])
    assert listed == {
        "frames/f_0001.png": ('strip', "//frames/f_0001.png", '', 'image', False),
        "stills/a.png": ('strip', "//stills/a.png", '', '', False),
        "stills/b.png": ('strip', "//stills/b.png", '', '', False),
        "clips/m.mov": ('strip', "//clips/m.mov", '', '', False),
    }


def test_a_list_over_the_cap_is_cut_and_says_so(blend, monkeypatch):
    """BA-PK-1: more leftovers than the cap (500, lowered here) are cut and the report says 'truncated'."""
    monkeypatch.setattr(leftover_walk, 'MAX_ENTRIES', 2)
    images = [_block(f"//tex/{n}.png", source='FILE') for n in "abc"]
    listed, truncated = _collect(F.data(blend, images=images, scenes=[_scene([])]))
    assert (sorted(listed), truncated) == (["tex/a.png", "tex/b.png"], True)


@pytest.mark.parametrize('field', ['path', 'raw', 'library'])
def test_an_over_long_path_raw_or_library_is_dropped_not_cut(blend, monkeypatch, field):
    """BA-PK-1: a leftover whose path, stored path or library path is over the limit is dropped (a cut one could
    name another file) and the report says 'truncated', so the parent shows PF-W2."""
    monkeypatch.setattr(leftover_walk, 'MAX_CHARS', len(str(blend.parent / 'tex' / 'ok.png')) + 5)
    long_library = F.library(blend.parent, "d/../" * 60 + "p.blend")  # long as stored, short once normalized
    long_library.filepath = "//" + "d/../" * 60 + "p.blend"
    long_one = {'path': _block("//tex/" + "x" * 40 + ".png", source='FILE'),
                'raw': _block("//tex/../tex/" + "y/../" * 60 + "z.png", source='FILE'),
                'library': _block("//tex/lib.png", long_library, source='FILE')}[field]
    images = [_block("//tex/ok.png", source='FILE'), long_one]
    listed, truncated = _collect(F.data(blend, images=images, scenes=[_scene([])]))
    assert (sorted(listed), truncated) == (["tex/ok.png"], True)
