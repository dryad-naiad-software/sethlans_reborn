# Blender add-on fixtures

Small `.blend` files and the files they refer to, for the Blender add-on's
tests (pre-flight facts, the packing child, the end-to-end send) and for the
chunk 0 probe in `tools/blender_addon_probe/`. `make_fixtures.py` builds
them; `fixture_scene.py` holds its scene helpers. The privacy check and two
helpers (`reset`, `write_png`) come from `../scenes/`.

| File | Blender | What it holds |
|---|---|---|
| `packable.blend` | 4.2, zstd | One plane emitting `//tex/red.png`, filling an orthographic camera; Cycles on the CPU, 1 sample, 32 x 32, frames 1-2, view transform Standard, so every pixel renders pure red |
| `mixed.blend` | 4.2, zstd | Scene `Main` (active): the red plane on the left half of the view (its material also holds the missing image `//tex/missing.png`), an image sequence `//seq/f_0001.png` (files `f_0001`..`f_0003`), a UDIM image `//udim/c.<UDIM>.png` (tiles 1001 and 1002), the object `Prop` linked from `//lib/props.blend` on the right half, a particle emitter whose point cache is baked to disk (`//blendcache_mixed/`, frames 0-2), a compositor File Output node (`//fileout/`) and Open Shading Language on. Scene `NoCam` has no camera |
| `lib/props.blend` | 4.2, zstd | The object `Prop` emitting its own `//wood.png` (blue), relative to the library |
| `brush45.blend` | 4.5, zstd | A mesh in Sculpt Mode with the essentials `Draw` brush active, saved in Sculpt Mode |
| `tex/red.png`, `lib/wood.png`, `seq/f_000[1-3].png`, `udim/c.100[12].png` | 4.2 | 4 x 4 PNGs of one colour |
| `blendcache_mixed/*.bphys` | 4.2 | The baked point cache of `mixed.blend` |

`tex/missing.png` does not exist on purpose.

## Regenerate

From the repository root, run the script with Blender 4.2 and then with
Blender 4.5 (the oldest version each file can be saved with: 4.2 is the
add-on's minimum, and brush assets came with 4.3):

```
<blender 4.2>/blender --background --factory-startup --python-exit-code 1 --python tests/assets/blender_addon/make_fixtures.py
<blender 4.5>/blender --background --factory-startup --python-exit-code 1 --python tests/assets/blender_addon/make_fixtures.py
```

Set `BLENDER_USER_RESOURCES` to a scratch folder first, so your own Blender
settings are not read. Add `-- --out <folder>` to write somewhere else, and
`-- --only <names>` to build only some fixtures: `packable`, `mixed` (4.2,
which also writes the PNGs) and `brush45` (4.5). Any other Blender version
stops with an error. Each run takes about a second.

## What opening them shows

- The brush file stores only a weak reference to the brush asset, not its
  path: opening it in Blender 4.5 or 5.x links the `Draw` brush from that
  Blender's own `datafiles/assets/brushes/`, so `bpy.utils.blend_paths()`
  lists a path under `bpy.utils.resource_path('LOCAL')` (5.x lists it twice).
  The file holds no install path.
- Blender 4.2 and 4.5 list the disk point cache in `blend_paths()` as an
  empty string; 5.x lists `//blendcache_mixed/` (with `\` on Windows).
- The files store every `//` path with `/` (`//tex/red.png`); Blender on
  Windows shows them with `\` (`//tex\red.png`) once loaded.

## Privacy

`make_fixtures.py` runs `../scenes/fixture_privacy.py` on every file it
writes; `tests/unit/tools/test_blender_addon_probe.py` runs it again on the
committed files. Blender 4.2 writes a library's absolute path
(`Library.filepath_abs`) into the file, computed from the saved file's
path, so `mixed.blend` links `Prop` before it is first saved: with no saved
path the absolute path stays `//lib/props.blend`.

The factory startup's sequencer carries a last image folder,
`//../../../../Desktop/` (`Editing.act_imagedir`, which Python cannot set),
so `reset()` in `../scenes/fixture_common.py` replaces it with a new, empty
sequencer. The privacy check refuses any path that climbs with `/..` and the
usual home-folder names (Desktop, Documents, Downloads, AppData).
