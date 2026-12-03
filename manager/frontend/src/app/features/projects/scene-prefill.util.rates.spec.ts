// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { VideoFramerate } from '../../core/services/animation.service';
import { SceneInfo } from '../../core/services/scene-info.types';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { sceneVersionError, sceneVideoFramerate } from './scene-prefill.util';

describe('sceneVideoFramerate (SC-FM-2 video frame rate)', () => {
  const listed: [string, number, number, VideoFramerate][] = [
    ['a whole rate', 25, 1, 25],
    // s45: Blender stores fps_base 1.001 as a 32-bit float.
    ['an NTSC pair (s45, 30 / 1.001)', 30, 1.0010000467300415, [30000, 1001]],
  ];
  for (const [label, fps, base, rate] of listed) {
    it(`selects ${label} with no note`, () => {
      expect(sceneVideoFramerate(s45SceneInfo({ fps, fps_base: base }))).toEqual({ rate, note: null });
    });
  }

  const unlisted: [string, number, number, string][] = [
    ['an unlisted whole rate', 12, 1, '12 fps'],
    ['an unlisted fractional rate', 25, 1.001, '24.975 fps'],
  ];
  for (const [label, fps, base, shown] of unlisted) {
    it(`selects 24 with a note naming ${label}`, () => {
      const { rate, note } = sceneVideoFramerate(s45SceneInfo({ fps, fps_base: base }));
      expect(rate).toBe(24);
      expect(note).toContain(`The scene's frame rate is ${shown}`);
    });
  }

  it('selects 24 with no note when the rate was not read', () => {
    expect(sceneVideoFramerate(null)).toEqual({ rate: 24, note: null });
    expect(sceneVideoFramerate(s45SceneInfo({ fps: null }))).toEqual({ rate: 24, note: null });
  });
});

describe('sceneVersionError (SC-FM-1 version error, SC-UP-6 text)', () => {
  const cases: [string, string | null, string | null, string | null][] = [
    ['a newer minor', '4.5', '4.2', 'This scene needs Blender 4.5 or newer; the job uses 4.2.'],
    ['a newer major', '5.0', '4.5', 'This scene needs Blender 5.0 or newer; the job uses 4.5.'],
    ['the same series', '4.5', '4.5', null],
    ['an older scene (s45, 3.6)', '3.6', '4.5', null],
    ['an unread minimum', null, '4.5', null],
  ];
  for (const [label, minBlender, series, expected] of cases) {
    it(`gives ${expected ? 'the refusal' : 'no error'} for ${label}`, () => {
      const info: SceneInfo = s45SceneInfo({ min_blender: minBlender });
      expect(sceneVersionError(info, series)).toBe(expected);
    });
  }
});
