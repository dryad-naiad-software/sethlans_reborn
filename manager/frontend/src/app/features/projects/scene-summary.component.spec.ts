// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { sceneSummaryRows } from './scene-summary.component';
import { SceneInfo } from '../../core/services/scene-info.types';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';

/** Blender scenes SC-FM-1: the summary lines of the scene read. */
describe('sceneSummaryRows (SC-FM-1)', () => {
  function rows(info: SceneInfo): Record<string, string> {
    return Object.fromEntries(sceneSummaryRows(info).map(r => [r.label, r.value]));
  }

  it('gives scene, engine, frames, resolution × scale, samples, camera and saved with (s45)', () => {
    expect(sceneSummaryRows(s45SceneInfo())).toEqual([
      { label: 'Scene', value: 'Shot' },
      { label: 'Engine', value: 'CYCLES' },
      { label: 'Frames', value: '0 to 48, step 2, current -3' },
      { label: 'Resolution', value: '1280 × 720 at 50 %' },
      { label: 'Samples', value: '37' },
      { label: 'Camera', value: 'CamMain' },
      { label: 'Saved with', value: 'Blender 4.5' },
    ]);
  });

  it('marks values the read could not get', () => {
    expect(rows(s45SceneInfo({
      scene_name: null, frame_start: null, frame_end: null, resolution_x: null, resolution_y: null,
      cycles_samples: null, camera_name: null, saved_with: null,
    }))).toEqual({
      Scene: '—', Engine: 'CYCLES', Frames: '—', Resolution: '—', Samples: 'Scene default',
      Camera: 'none', 'Saved with': '—',
    });
  });

  const samples: [string, Partial<SceneInfo>, string][] = [
    ['Eevee samples for Eevee', { engine_choice: 'BLENDER_EEVEE_NEXT' }, '64'],
    ['no samples for Workbench', { engine_choice: 'WORKBENCH' }, '—'],
  ];
  for (const [label, overrides, expected] of samples) {
    it(`shows ${label}`, () => {
      expect(rows(s45SceneInfo(overrides))['Samples']).toBe(expected);
    });
  }
});
