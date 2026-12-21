// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/**
 * The scene's own settings, read by the manager at upload (Blender scenes
 * SC-RD-6..8). The manager's reply check (`services/scene_info/reply.py`
 * `SCHEMA`) gives exactly these keys; a value it could not read is `null`.
 */

/** `engine_choice`: the engine Sethlans renders the scene with, or `null`. */
export type SceneEngineChoice = 'CYCLES' | 'BLENDER_EEVEE_NEXT' | 'WORKBENCH';

/** `cycles_feature_set` as stored in the scene. */
export type SceneFeatureSet = 'SUPPORTED' | 'EXPERIMENTAL';

export type MissingFileKind = 'image' | 'library' | 'sound' | 'movie' | 'volume' | 'font' | 'cache';

/** One external file that is not in the upload (SC-RD-7). */
export interface MissingFile {
  path: string;
  kind: MissingFileKind;
  reason: string;
}

export interface SceneInfo {
  scene_name: string | null;
  /** The stored engine name, e.g. `CYCLES` or `BLENDER_EEVEE_NEXT`. */
  engine: string | null;
  engine_choice: SceneEngineChoice | null;
  frame_start: number | null;
  frame_end: number | null;
  /** May be below 0; jobs refuse frames below 0. */
  frame_current: number | null;
  frame_step: number | null;
  resolution_x: number | null;
  resolution_y: number | null;
  resolution_percentage: number | null;
  fps: number | null;
  /** A float; NTSC scenes store about 1.001. */
  fps_base: number | null;
  eevee_samples: number | null;
  cycles_samples: number | null;
  cycles_feature_set: SceneFeatureSet | null;
  camera_name: string | null;
  uses_compositor: boolean | null;
  /** `"major.minor"` of the Blender that saved the file. */
  saved_with: string | null;
  /** `"major.minor"` of the oldest Blender that opens the file. */
  min_blender: string | null;
  scene_count: number;
  scene_names: string[];
  external_files: number;
  missing_files: MissingFile[];
  /** Missing files beyond the listed 200. */
  missing_more: number;
  /** Files named outside the scene's own folder (an absolute or network path, or one climbing out). */
  outside_files: MissingFile[];
  /** Paths the read could not check (budget, strips, tiles); a person's job is refused above 0. */
  outside_unchecked: number;
  warnings: string[];
}

/** Where an asset's scene read stands (an Unreal asset has `''`). */
export type SceneStatus = 'ready' | 'choose' | 'failed';

/** `.blend` or `.zip`, from the extension and first bytes (an Unreal asset has `''`). */
export type SceneKind = 'blend' | 'zip';

/**
 * A job's `cycles_feature_set`. `SCENE` (the default) keeps the scene's own
 * feature set: the manager sends no `cycles.feature_set` key (SC-FM-3).
 */
export type CyclesFeatureSet = 'SCENE' | SceneFeatureSet;
