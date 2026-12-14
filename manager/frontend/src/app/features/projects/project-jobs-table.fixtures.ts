// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Job } from '../../core/services/job.service';
import { TiledJob } from '../../core/services/tiled-job.service';
import { Animation } from '../../core/services/animation.service';

/** Test rows for the project jobs table specs; each spec overrides what it checks. */
export function makeJob(overrides: Partial<Job> = {}): Job {
  return {
    id: 1, name: 'Single Job',
    asset: null as any,
    output_file_pattern: '//render/test_####.png',
    start_frame: 1, end_frame: 1,
    status: 'QUEUED', priority: 1, is_paused: false, status_display: 'Queued',
    assigned_worker: null, assigned_worker_hostname: null, assigned_worker_name: null,
    animation: null, tiled_job: null, animation_frame: null,
    submitted_at: '2025-06-03T00:00:00Z',
    started_at: null, completed_at: null,
    blender_version: null,
    effective_blender_version: { series: '4.2', resolved_version: '4.2.1' },
    render_engine: 'CYCLES', render_device: 'ANY',
    cycles_feature_set: 'SUPPORTED',
    render_settings: {}, last_output: '', error_message: '',
    render_time_seconds: null,
    output_file: null, thumbnail: null,
    ...overrides,
  };
}

export function makeTiledJob(overrides: Partial<TiledJob> = {}): TiledJob {
  return {
    id: 'tiled-uuid', name: 'Tiled Job',
    status: 'DONE', priority: 1, progress: '16/16',
    total_tiles: 16, completed_tiles: 16,
    project: 'proj-uuid', project_details: null as any,
    asset: null as any,
    final_resolution_x: 1920, final_resolution_y: 1080,
    tile_count_x: 4, tile_count_y: 4,
    blender_version: null,
    effective_blender_version: { series: '4.2', resolved_version: '4.2.1' },
    render_engine: 'CYCLES', render_device: 'ANY',
    cycles_feature_set: 'SUPPORTED', render_settings: {},
    submitted_at: '2025-06-02T00:00:00Z',
    completed_at: '2025-06-02T01:00:00Z',
    total_render_time_seconds: 120,
    output_file: null, thumbnail: null,
    ...overrides,
  };
}

export function makeAnimation(overrides: Partial<Animation> = {}): Animation {
  return {
    id: 1, name: 'Walk Cycle',
    status: 'RENDERING', priority: 1, progress: '100/250',
    total_frames: 250, completed_frames: 100,
    project: 'proj-uuid', project_details: null as any,
    asset: null as any,
    output_file_pattern: '//render/walk_####.png',
    start_frame: 1, end_frame: 250, frame_step: 1,
    blender_version: null,
    effective_blender_version: { series: '4.2', resolved_version: '4.2.1' },
    render_engine: 'CYCLES', render_device: 'ANY',
    cycles_feature_set: 'SUPPORTED', render_settings: {},
    tiling_config: 'NONE',
    submitted_at: '2025-06-01T00:00:00Z',
    completed_at: null,
    total_render_time_seconds: 500,
    thumbnail: null, frames: [],
    videos: [],
    ...overrides,
  };
}
