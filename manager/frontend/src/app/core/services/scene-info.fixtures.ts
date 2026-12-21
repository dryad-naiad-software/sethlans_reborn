// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** Test fixtures: `scene_info` as the manager's scene read returns it. */
import { SceneInfo } from './scene-info.types';

/**
 * The read of the test scene `tests/assets/scenes/s45.json` (Cycles, 37
 * samples, EXPERIMENTAL, 1280x720 at 50 %, NTSC 29.97 fps, frames 0-48
 * step 2, current frame -3), plus the list fields of the reply schema.
 */
export function s45SceneInfo(overrides: Partial<SceneInfo> = {}): SceneInfo {
  return {
    scene_name: 'Shot', engine: 'CYCLES', engine_choice: 'CYCLES',
    frame_start: 0, frame_end: 48, frame_current: -3, frame_step: 2,
    resolution_x: 1280, resolution_y: 720, resolution_percentage: 50,
    fps: 30, fps_base: 1.0010000467300415,
    eevee_samples: 64, cycles_samples: 37, cycles_feature_set: 'EXPERIMENTAL',
    camera_name: 'CamMain', uses_compositor: false, saved_with: '4.5', min_blender: '3.6',
    scene_count: 2, scene_names: ['Scene', 'Shot'],
    external_files: 0, missing_files: [], missing_more: 0, outside_files: [], outside_unchecked: 0, warnings: [],
    ...overrides,
  };
}
