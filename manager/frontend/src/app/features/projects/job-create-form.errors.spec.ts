// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { parseJobCreateError } from './job-create-form.errors';

/**
 * Blender scenes SC-UP-6 and SC-UP-7: the scene refusals of `asset_id` (SC-UP-6) and
 * the frame refusals (SC-UP-7) are shown as sent, after the generic DRF
 * fields and before the video_settings message. The video and fallback
 * texts are covered in job-create-form.component.spec.ts.
 */
describe('parseJobCreateError scene and frame refusals (SC-UP-6, SC-UP-7)', () => {
  const cases: [string, Record<string, unknown>, string][] = [
    ['name before asset_id', { name: ['Taken.'], asset_id: ['Choose the .blend first.'] }, 'Taken.'],
    ['the asset_id refusal', { asset_id: ['This scene needs Blender 4.5 or newer.'] },
      'This scene needs Blender 4.5 or newer.'],
    ['asset_id before the frame keys', { start_frame: ['Below 0.'], asset_id: ['Upload it again.'] }, 'Upload it again.'],
    ['the first frame key in start, end, step order', { frame_step: ['Step.'], end_frame: ['End.'] }, 'End.'],
    ['a frame key before video_settings', { video_settings: ['video_assembly_unavailable'], frame_step: ['Step.'] },
      'Step.'],
    ['the fallback for a non-text asset_id', { asset_id: [{ code: 'x' }] }, 'Failed to create job'],
  ];
  for (const [label, body, expected] of cases) {
    it(`shows ${label}`, () => {
      expect(parseJobCreateError(body)).toBe(expected);
    });
  }
});
