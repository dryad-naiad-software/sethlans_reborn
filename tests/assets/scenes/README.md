# Scene-reader fixtures

Small `.blend` files and one zip for the scene reader's tests, made by
`make_fixtures.py` with a Blender 4.5 build and a Blender 5.0 build. Each
fixture has a `<fixture>.json` with the values the reader must give (SC-RD-6).

| File | Blender | What it holds |
|---|---|---|
| `s45.blend` | 4.5, plain | Two scenes; the second (`Shot`) is active: Cycles 37 samples, `EXPERIMENTAL`, frames 0-48 step 2, current frame -3, 1280x720 at 50 %, 30 fps (base 1.001), camera `CamMain` |
| `s45p.blend` | 4.5, plain | A packed library (`//props.blend`) with a linked object |
| `s50.blend` | 5.0, zstd | Eevee 16 samples, Cycles samples never set, compositor on; refers to the zip's images and library |
| `s50c.blend` | 5.0, plain | Cycles 64 samples |
| `s50z.zip` | 5.0 | `s50.blend` (the same bytes as above), `tex/red.png`, an image sequence `seq/f_0001.png`..`f_0003.png`, UDIM tiles `udim/c.1001.png` and `c.1002.png`, a linked library `lib/props.blend` with its own image `lib/wood.png`, and a second `.blend` (`other.blend`, Workbench) |

## Regenerate

From the repository root, run the script once with each Blender build:

```
<blender 4.5>/blender --background --factory-startup --python-exit-code 1 --python tests/assets/scenes/make_fixtures.py
<blender 5.0>/blender --background --factory-startup --python-exit-code 1 --python tests/assets/scenes/make_fixtures.py
```

Add `-- --out <folder>` to write somewhere else. The script renders nothing
and takes a few seconds per build. Any other Blender version stops with an
error, and so does a setting Blender did not keep (for example a negative
current frame, which Blender clamps to 0 unless negative frames are allowed).

## The JSON files

Each `<fixture>.json` maps every `.blend` of the fixture (the file itself, or
each `.blend` entry of the zip) to its SC-RD-6 values, read from `bpy` just
before the save:

- The scene is the window's scene (`window_manager.windows[0].scene`); the
  save writes it as `FileGlobal.curscene`.
- `engine_choice` maps the engine as SC-RD-6 says.
- `cycles_samples` and `cycles_feature_set` are `null` when the file stores no
  value. Blender 5.0 has no Cycles feature set, so it is always `null` there.
- `saved_with` and `min_blender` follow Blender's own style: `2.77` and `2.70`
  below 3.0, `3.6`, `4.5` and `5.0` from 3.0 on.
- `min_blender` is `FileGlobal.minversion`, which Python cannot read; the
  script takes it from its `MIN_BLENDER` table (4.5 writes 306, 5.0 writes 405).
- `fps_base` is the stored 32-bit float, so 1.001 reads as 1.0010000467300415.

`test_scene.json` and `bmw27.json` describe `../test_scene.blend` (Blender
4.5) and `../bmw27.blend` (2.77, gzip). They hold the values **stored in the
files**, read from their DNA, not what `bpy` shows: Blender updates old files
when it opens them. For `bmw27.blend`, `bpy` shows 1225 Cycles samples (the
file stores 35 with square samples on) and 64 Eevee samples (the file has no
Eevee settings, so `null`); Blender 5.0 also drops its `EXPERIMENTAL` feature
set and shows `test_scene.blend`'s engine as `BLENDER_EEVEE`.

## Privacy check

`fixture_privacy.py` reads back every file the script saves, and every member
of the zip (decompressed with the `zstandard` module that Blender bundles). It
stops the script if a file holds any 12 characters of the output folder's
absolute path, the user's home folder name or login, the host name, `_build`,
`sethlans_reborn`, a `/Users/` or `/home/` path, or a drive-letter path.
Blender's own struct and field names (the DNA1 block) are not searched.

## Notes

- Linking leaves the library's absolute build path in `Library.name` after
  the NUL that ends the relative path. The script overwrites it with
  underscores before setting the real `//` path, and builds in `<out>/_build`
  (deleted at the end), never in the system temp folder. Images get their
  `//` path directly, so their paths carry no such tail.
- Only directly linked IDs are written to the main file, as `ID` placeholder
  blocks; the library's own image does not appear in `s50.blend`.
- The `.blend` bytes differ from run to run; the JSON files do not.
