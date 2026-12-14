// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  buildSingleJobPayload, buildTiledJobPayload, buildAnimationPayload, SceneContext,
} from './job-create-payload.util';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';

/**
 * Issue #244, Blender scenes SC-FM-3: with the feature set field unchanged
 * (or hidden), the payload sends `cycles_feature_set` `SCENE` and never a
 * `cycles.feature_set` render setting; the manager adds that key only for
 * a job whose own value is not `SCENE`.
 */

type FormValues = Parameters<typeof buildSingleJobPayload>[0];

function formValues(overrides: Partial<FormValues> = {}): FormValues {
  return {
    name: 'Shot 010', renderEngine: 'CYCLES', renderDevice: 'GPU',
    samples: 128, featureSet: 'SCENE', resolutionX: 1920, resolutionY: 1080, resolutionPercentage: 100,
    outputFormat: 'PNG', jpegQuality: 90, colorDepth: '8',
    frame: 1, tilingConfig: '2x2',
    startFrame: 1, endFrame: 10, frameStep: 1, animTilingConfig: '2x2',
    generateVideo: true, videoPreset: 'custom', videoFramerate: 24,
    videoContainer: 'mp4', videoCodec: 'h264', videoCrf: 23,
    ...overrides,
  };
}

/** Every key at any depth of a payload, so nested settings are checked too. */
function allKeys(value: unknown): string[] {
  if (value === null || typeof value !== 'object') return [];
  return Object.entries(value as Record<string, unknown>)
    .flatMap(([key, child]) => [key, ...allKeys(child)]);
}

function expectNoFeatureSet(payload: { cycles_feature_set?: string; render_settings?: object }): void {
  expect(payload.cycles_feature_set).toBe('SCENE');
  expect(allKeys(payload.render_settings).filter(k => k.includes('feature_set'))).toEqual([]);
}

describe('job-create-payload.util (feature set SCENE when unchanged, #244)', () => {
  for (const engine of ['CYCLES', 'BLENDER_EEVEE_NEXT', 'WORKBENCH']) {
    describe(`with render engine ${engine}`, () => {
      const v = formValues({ renderEngine: engine });

      it('should build a single job payload without a feature set', () => {
        const payload = buildSingleJobPayload(v, 7);
        expect(payload.render_engine).toBe(engine);
        expectNoFeatureSet(payload);
      });

      it('should build a tiled job payload without a feature set', () => {
        const payload = buildTiledJobPayload(v, 'project-uuid', 7);
        expect(payload.render_engine).toBe(engine);
        expectNoFeatureSet(payload);
      });

      it('should build an animation payload without a feature set', () => {
        const payload = buildAnimationPayload(v, 'project-uuid', 7);
        expect(payload.render_engine).toBe(engine);
        expect(payload.video_settings).toBeDefined();
        expectNoFeatureSet(payload);
      });
    });
  }

  it('should build an animation payload without video settings or a feature set', () => {
    const payload = buildAnimationPayload(
      formValues({ generateVideo: false, animTilingConfig: 'NONE' }), 'project-uuid', 7,
    );
    expect(payload.video_settings).toBeUndefined();
    expectNoFeatureSet(payload);
  });
});

/**
 * Blender scenes SC-FM-3, test 25: each payload diffs against the scene in
 * its own resolution mode. Unchanged s45 values (1280x720 at 50 %): a tiled
 * job still sends its 100 % size and the percentage, a tiled animation X, Y
 * and the percentage, an untiled render neither (#397).
 */
describe('job-create-payload.util with scene values (SC-FM-3)', () => {
  const scene: SceneContext = { info: s45SceneInfo(), featureSetShown: true };
  const v = formValues({
    samples: 37, featureSet: 'EXPERIMENTAL', resolutionX: 1280, resolutionY: 720, resolutionPercentage: 50,
  });
  const format = { 'render.image_settings.file_format': 'PNG' };

  it('always sends the final size and the percentage for a tiled job', () => {
    const payload = buildTiledJobPayload(v, 'project-uuid', 7, scene);
    expect([payload.final_resolution_x, payload.final_resolution_y]).toEqual([1280, 720]);
    expect(payload.render_settings).toEqual({ ...format, 'render.resolution_percentage': 50 });
  });

  it('always sends X, Y and the percentage for a tiled animation, none for an untiled one', () => {
    expect(buildAnimationPayload(v, 'project-uuid', 7, scene).render_settings).toEqual({
      ...format, 'render.resolution_x': 1280, 'render.resolution_y': 720, 'render.resolution_percentage': 50,
    });
    const untiled = formValues({ ...v, animTilingConfig: 'NONE' });
    expect(buildAnimationPayload(untiled, 'project-uuid', 7, scene).render_settings).toEqual(format);
  });

  it('passes a chosen priority through (PR-2)', () => {
    expect(buildSingleJobPayload(formValues({ priority: 3 }), 7).priority).toBe(3);
    expect(buildTiledJobPayload(formValues({ priority: 0 }), 'p', 7).priority).toBe(0);
    expect(buildAnimationPayload(formValues({ priority: 2 }), 'p', 7).priority).toBe(2);
  });
});
