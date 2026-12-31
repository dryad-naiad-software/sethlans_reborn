// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { CurrentRender, ProjectDetail } from '../../core/services/project.service';

export function renderRow(patch: Partial<CurrentRender> = {}): CurrentRender {
  return {
    kind: 'animation', id: '1', name: 'Final', state: 'rendering', done: 154, total: 240, failed: 0, unit: 'frames',
    thumbnail: null, estimated_seconds_left: null, finished_at: null, ...patch,
  };
}

/** A project as the list answers it; `render` null is a project without renders. */
export function projectRow(
  name: string, render: Partial<CurrentRender> | null = {}, patch: Partial<ProjectDetail> = {},
): ProjectDetail {
  return {
    id: name.toLowerCase().replaceAll(' ', '-'), name, renderer: 'BLENDER', blender_version: 1,
    blender_version_details: null, engine_build: '', created_at: '2026-01-01T00:00:00Z', is_paused: false,
    unreal_measurement: null, renders_total: render ? 1 : 0, last_activity: '2026-01-01T00:00:00Z',
    current_render: render && renderRow(render), ...patch,
  };
}
