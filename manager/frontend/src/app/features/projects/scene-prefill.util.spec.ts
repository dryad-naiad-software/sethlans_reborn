// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { SceneInfo } from '../../core/services/scene-info.types';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import {
  FIXED_VALUES, SceneDiffValues, featureSetToSend, sceneRenderSettings,
  scenePrefill, unknownEngineNote,
} from './scene-prefill.util';

/** Blender scenes test 25 (SC-FM-2..4): the prefill and the "only changed values" diff. */

const S45 = s45SceneInfo();
const EEVEE = s45SceneInfo({ engine: 'BLENDER_EEVEE', engine_choice: 'BLENDER_EEVEE_NEXT', cycles_feature_set: null });
const WORKBENCH = s45SceneInfo({ engine: 'BLENDER_WORKBENCH', engine_choice: 'WORKBENCH' });
const UNKNOWN = s45SceneInfo({ engine: 'OCTANE', engine_choice: null });

/** The form left as the s45 scene prefilled it. */
function unchanged(overrides: Partial<SceneDiffValues> = {}): SceneDiffValues {
  return {
    renderEngine: 'CYCLES', samples: 37, resolutionX: 1280, resolutionY: 720, resolutionPercentage: 50,
    ...overrides,
  };
}

describe('scenePrefill (SC-FM-2)', () => {
  const sceneFrames = { resolutionX: 1280, resolutionY: 720, resolutionPercentage: 50,
    frame: 0, startFrame: 0, endFrame: 48, frameStep: 2 };
  const cases: [string, SceneInfo, string | null, number | null][] = [
    ['Cycles with its cycles_samples', S45, 'CYCLES', 37],
    ['Eevee with its eevee_samples', EEVEE, 'BLENDER_EEVEE_NEXT', 64],
    ['Workbench with no samples', WORKBENCH, 'WORKBENCH', null],
    ['an unknown engine with nothing selected', UNKNOWN, null, null],
    ['Cycles with unread samples left empty', s45SceneInfo({ cycles_samples: null }), 'CYCLES', null],
  ];
  for (const [label, info, engine, samples] of cases) {
    it(`prefills ${label}, plus the scene's resolution and frames`, () => {
      expect(scenePrefill(info)).toEqual(jasmine.objectContaining({ renderEngine: engine, samples, ...sceneFrames }));
    });
  }

  for (const [current, start, frame] of [[-3, 5, 5], [-3, -5, 0], [0, 5, 0], [7, 5, 7]]) {
    it(`#902: one picture of a scene at frame ${current} that begins at ${start} starts at ${frame}`, () => {
      expect(scenePrefill(s45SceneInfo({ frame_current: current, frame_start: start })).frame).toBe(frame);
    });
  }

  it("prefills the scene's feature set, or SCENE when the scene has none", () => {
    expect(scenePrefill(S45).featureSet).toBe('EXPERIMENTAL');
    expect(scenePrefill(EEVEE).featureSet).toBe('SCENE');
  });

  it('#437 a re-render feature set wins over the scene\'s; SCENE keeps the scene\'s', () => {
    expect(scenePrefill(S45, { renderType: 'single', featureSet: 'SUPPORTED' }).featureSet).toBe('SUPPORTED');
    expect(scenePrefill(S45, { renderType: 'single', featureSet: 'SCENE' }).featureSet).toBe('EXPERIMENTAL');
  });

  it('opens with the fixed values and SCENE without scene values (SC-FM-4)', () => {
    expect(scenePrefill(null)).toEqual({ ...FIXED_VALUES, featureSet: 'SCENE' });
  });

  it("gives an earlier job's values (re-render) precedence over the scene's", () => {
    const p = scenePrefill(S45, { renderType: 'single', samples: 64, resolutionPercentage: 100 });
    expect(p).toEqual(jasmine.objectContaining({ samples: 64, resolutionPercentage: 100, resolutionX: 1280 }));
  });

  it("warns only when the scene's engine is one Sethlans does not render", () => {
    expect(unknownEngineNote(UNKNOWN)).toContain("'OCTANE'");
    expect(unknownEngineNote(S45)).toBeNull();
    expect(unknownEngineNote(null)).toBeNull();
  });
});

describe('sceneRenderSettings (SC-FM-3, SC-FM-4)', () => {
  const plain: [string, SceneInfo, Partial<SceneDiffValues>, Record<string, unknown>][] = [
    ['unchanged values send no samples or resolution keys', S45, {}, {}],
    ['changed Cycles samples send cycles.samples', S45, { samples: 64 }, { 'cycles.samples': 64 }],
    ['changed Eevee samples send eevee.taa_render_samples', EEVEE,
      { renderEngine: 'BLENDER_EEVEE_NEXT', samples: 32 }, { 'eevee.taa_render_samples': 32 }],
    ['Workbench sends no samples', WORKBENCH, { renderEngine: 'WORKBENCH', samples: 99 }, {}],
    ['a value over unread scene samples is sent', s45SceneInfo({ cycles_samples: null }),
      { samples: 50 }, { 'cycles.samples': 50 }],
    ['an empty samples field (scene default) sends none', S45, { samples: null }, {}],
    ['a changed X sends X and Y together', S45, { resolutionX: 1920 },
      { 'render.resolution_x': 1920, 'render.resolution_y': 720 }],
    ['a changed Scale % alone sends only the percentage', S45, { resolutionPercentage: 100 },
      { 'render.resolution_percentage': 100 }],
  ];
  for (const [label, info, overrides, expected] of plain) {
    it(label, () => {
      expect(sceneRenderSettings(unchanged(overrides), info, 'plain')).toEqual(expected);
    });
  }

  // Tiled renders (always X, Y and the percentage, #397) are covered per payload in
  // job-create-payload.util.spec.ts, where the resolution mode is chosen.

  it('sends every value without scene values (SC-FM-4)', () => {
    expect(sceneRenderSettings(unchanged(), null, 'plain')).toEqual({
      'cycles.samples': 37, 'render.resolution_x': 1280, 'render.resolution_y': 720,
      'render.resolution_percentage': 50,
    });
  });
});

describe('featureSetToSend (SC-FM-3)', () => {
  const cases: [string, SceneInfo | null, 'SCENE' | 'SUPPORTED' | 'EXPERIMENTAL', boolean, string][] = [
    ["the prefilled scene's value sends SCENE", S45, 'EXPERIMENTAL', true, 'SCENE'],
    ['a changed value is sent', S45, 'SUPPORTED', true, 'SUPPORTED'],
    ['a hidden field sends SCENE', S45, 'SUPPORTED', false, 'SCENE'],
  ];
  for (const [label, info, value, shown, expected] of cases) {
    it(label, () => {
      expect(featureSetToSend(value, info, shown)).toBe(expected);
    });
  }
});
