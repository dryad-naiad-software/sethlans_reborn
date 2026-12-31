// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ProjectRender, RenderPicture, RenderPiece } from '../../core/services/project-renders.service';
import { Job } from '../../core/services/job.service';

/** Test fixtures in the API's shape: a render of a project, its pictures, a job. */

export function render(overrides: Partial<ProjectRender> = {}): ProjectRender {
  return {
    kind: 'animation', id: '1', name: 'Final', state: 'rendering', done: 154, total: 240, failed: 0, unit: 'frames',
    thumbnail: '/media/154.png', estimated_seconds_left: 2400, finished_at: null, submitted_at: '2026-06-15T06:00:00Z',
    started_at: '2026-06-15T06:15:00Z', render_time_seconds: 3600, priority: 1, size: { width: 1920, height: 1080 },
    machines: ['Workstation 1'], videos: 'none', actions: ['pause', 'delete', 'download', 'priority'], reason: null, first_failure: null,
    ...overrides,
  };
}

export function picture(frame: number | null, overrides: Partial<RenderPicture> = {}): RenderPicture {
  return { frame, thumbnail: `/media/${frame}.png`, image: `/media/full/${frame}.png`, large: null, ...overrides };
}

/** A finished frame. */
export function piece(frame: number, overrides: Partial<RenderPiece> = {}): RenderPiece {
  return {
    id: String(frame), job: frame, name: `Frame ${frame}`, state: 'done', thumbnail: null, image: `/media/${frame}.png`,
    render_time_seconds: 125, attempt_note: null, reason: null, machine: 'Workstation 1', rendered_on: null,
    rendered_on_unknown: null, actions: [], ...overrides,
  };
}

export function failedPiece(frame: number, overrides: Partial<RenderPiece> = {}): RenderPiece {
  return piece(frame, { state: 'failed', image: null, render_time_seconds: null, reason: 'Blender stopped.', actions: ['retry'], ...overrides });
}

export function job(overrides: Partial<Job> = {}): Job {
  return {
    id: 5, name: 'Final_Frame_0003', asset: {} as Job['asset'], output_file_pattern: 'a_####', start_frame: 3, end_frame: 3,
    status: 'DONE', is_paused: false, status_display: '', priority: 1, assigned_worker: 1, assigned_worker_hostname: 'ws1',
    assigned_worker_name: 'Workstation 1', rendered_on: null, rendered_on_unknown: null, animation: 1, tiled_job: null, animation_frame: null,
    submitted_at: '2026-06-15T06:00:00Z', started_at: null, completed_at: null, blender_version: 1,
    effective_blender_version: { series: '4.5', resolved_version: '4.5.3' }, render_engine: 'CYCLES', render_device: 'GPU',
    cycles_feature_set: 'EXPERIMENTAL', render_settings: { 'cycles.samples': 64, 'render.resolution_percentage': 50 },
    last_output: '', error_message: '', render_time_seconds: 125, output_file: '/media/3.png', thumbnail: null,
    ...overrides,
  };
}
