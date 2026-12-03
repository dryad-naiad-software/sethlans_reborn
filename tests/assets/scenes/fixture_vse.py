# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The sequencer fixtures of ``make_fixtures.py`` (Blender scenes spec, chunk 1b).

``s50v.zip`` (Blender 5.0, zstd) and ``s45v.blend`` (Blender 4.5, plain)
hold one sequencer with every strip kind (SC-RD-11) and an Alembic cache
sequence (SC-RD-7, D8). Every path is given as a ``//`` path, so no
absolute path is ever stored; the render output path, the one absolute
path the build needs, is overwritten before the save.
"""

import os
import shutil
import struct
import wave

import bpy
from fixture_common import PRIVACY, SERIES, reset, save, write_json, write_png, write_zip

# The zip leaves out slide_b.png and holds single.png as Single.png (a case-only match).
IMAGES = ("Single.png", "seq/f_0001.png", "seq/f_0002.png", "seq/f_0003.png", "slide_a.png", "inmeta.png")


def strips_of(owner):
    """The strip collection of a sequence editor or a meta strip (``sequences`` before 4.4)."""
    return owner.strips if hasattr(owner, "strips") else owner.sequences


def effect(strips, **kw):
    """A new effect strip; 5.0 takes a length instead of an end frame."""
    if SERIES >= (5, 0):
        kw["length"] = kw.pop("frame_end") - kw["frame_start"]
    return strips.new_effect(**kw)


def write_wav(path):
    """A 0.1 s silent mono WAV."""
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(struct.pack("<800h", *([0] * 800)))


def render_movie(media):
    """Render two frames of a colour strip to ``media/clip.mp4`` (and a copy, ``deep.mp4``)."""
    src = bpy.data.scenes.new("MovieSrc")
    src.render.resolution_x = src.render.resolution_y = 16
    src.frame_start, src.frame_end = 1, 2
    src.render.use_sequencer = True
    effect(strips_of(src.sequence_editor_create()), name="C", type="COLOR", channel=1, frame_start=1, frame_end=3)
    settings = src.render.image_settings
    if hasattr(settings, "media_type"):
        settings.media_type = "VIDEO"
    settings.file_format = "FFMPEG"
    src.render.ffmpeg.format, src.render.ffmpeg.codec = "MPEG4", "H264"
    src.render.filepath = str(media / "clip_")
    with bpy.context.temp_override(scene=src):
        bpy.ops.render.render(animation=True, scene=src.name)
    src.render.filepath = "//" + "_" * 1000  # overwrite the absolute path before it is saved
    src.render.filepath = "//render_"
    rendered = [name for name in os.listdir(media) if name.startswith("clip_")]
    if len(rendered) != 1:
        raise RuntimeError("expected one rendered movie, got %r" % rendered)
    os.replace(media / rendered[0], media / "clip.mp4")
    shutil.copyfile(media / "clip.mp4", media / "deep.mp4")
    return src


def write_media(stage):
    """The media files the zip holds."""
    media = stage / "media"
    for name in IMAGES:
        write_png(media / name, (0.2, 0.4, 0.6, 1))
    write_wav(media / "tone.wav")


def export_cache(scene, stage):
    """Export a triangle to ``cache/c_0001.abc`` and ``c_0002.abc``.

    Run before the file is first saved: Alembic stores the saved file's path
    in its archive description, and an unsaved file has none.
    """
    mesh = bpy.data.meshes.new("TriMesh")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    scene.collection.objects.link(bpy.data.objects.new("Tri", mesh))
    (stage / "cache").mkdir(parents=True, exist_ok=True)
    for frame in (1, 2):
        scene.frame_set(frame)
        bpy.ops.wm.alembic_export(filepath=str(stage / "cache" / ("c_%04d.abc" % frame)), start=frame, end=frame)
    scene.frame_set(1)


def import_cache(stage):
    """Import the two Alembic files as one cache sequence (``is_sequence``)."""
    bpy.ops.wm.alembic_import(filepath=str(stage / "cache" / "c_0001.abc"), is_sequence=True)
    cache = bpy.data.cache_files[0]
    cache.filepath = "//" + "_" * 1000  # overwrite the absolute import path before it is saved
    cache.filepath = "//cache/c_0001.abc"
    if not cache.is_sequence:
        raise RuntimeError("the Alembic cache is not a sequence")


def add_strips(scene, src):
    """Every strip kind, with a meta holding an image and a second meta with a movie."""
    strips = strips_of(scene.sequence_editor_create())
    strips.new_image(name="ImgSingle", filepath="//media/single.png", channel=1, frame_start=1)
    seq = strips.new_image(name="ImgSeq", filepath="//media/seq/f_0001.png", channel=2, frame_start=1)
    seq.elements.append("f_0002.png")
    seq.elements.append("f_0003.png")
    slides = strips.new_image(name="ImgSlides", filepath="//media/slide_a.png", channel=3, frame_start=1)
    slides.elements.append("slide_b.png")
    strips.new_movie(name="Mov", filepath="//media/clip.mp4", channel=4, frame_start=1)
    strips.new_sound(name="Snd", filepath="//media/tone.wav", channel=5, frame_start=1)
    strips.new_scene(name="Scn", scene=src, channel=6, frame_start=1)
    strips.new_clip(name="Clp", clip=bpy.data.movieclips.load("//media/clip.mp4"), channel=7, frame_start=1)
    strips.new_mask(name="Msk", mask=bpy.data.masks.new("Msk"), channel=8, frame_start=1)
    for channel, (name, kind) in enumerate((("Col", "COLOR"), ("Txt", "TEXT"), ("Adj", "ADJUSTMENT")), 9):
        effect(strips, name=name, type=kind, channel=channel, frame_start=1, frame_end=6)
    first = effect(strips, name="CA", type="COLOR", channel=12, frame_start=1, frame_end=6)
    second = effect(strips, name="CB", type="COLOR", channel=13, frame_start=1, frame_end=6)
    effect(strips, name="Cross", type="CROSS", channel=14, frame_start=1, frame_end=6, input1=first, input2=second)
    meta = strips.new_meta(name="Meta1", channel=15, frame_start=1)
    strips_of(meta).new_image(name="InMeta", filepath="//media/inmeta.png", channel=1, frame_start=1)
    inner = strips_of(meta).new_meta(name="Meta2", channel=2, frame_start=1)
    strips_of(inner).new_movie(name="DeepMov", filepath="//media/deep.mp4", channel=1, frame_start=1)
    kinds = sorted({strip.type for strip in strips_of(scene.sequence_editor)})
    if len(kinds) != 11:  # image, movie, sound, scene, clip, mask, colour, text, adjustment, cross, meta
        raise RuntimeError("strip kinds made: %r" % kinds)


def build_vse(stage, name, compress):
    """The sequencer fixture saved as ``stage/name``; its SC-RD-6 values."""
    scene = reset()
    blend = stage / name
    export_cache(scene, stage)
    save(blend)  # so the // paths resolve against the stage
    write_media(stage)
    src = render_movie(stage / "media")
    import_cache(stage)
    add_strips(scene, src)
    bpy.context.window_manager.windows[0].scene = scene
    return save(blend, {"scene_name": "Scene", "scene_count": 2}, compress=compress, remap=False)


def make_s50v(out, tmp):
    """5.0 zstd, zipped with its media (one image left out, one in another letter case)."""
    stage = tmp / "s50v"
    values = build_vse(stage, "s50v.blend", compress=True)
    write_zip(stage, out / "s50v.zip")
    print("\n".join(PRIVACY.check_file(out / "s50v.zip")))
    write_json(out / "s50v.json", {"s50v.blend": values})


def make_s45v(out, tmp):
    """4.5 plain, the same sequencer, as a ``.blend`` asset."""
    stage = tmp / "s45v"
    values = build_vse(stage, "s45v.blend", compress=False)
    shutil.copyfile(stage / "s45v.blend", out / "s45v.blend")
    print("\n".join(PRIVACY.check_file(out / "s45v.blend")))
    write_json(out / "s45v.json", {"s45v.blend": values})
