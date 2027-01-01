// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/**
 * The create form's scene prefill and its "only changed values" diff
 * (Blender scenes SC-FM-2..5).
 *
 * With scene values (`scene_info` of a `ready` asset) the form opens with
 * the scene's own settings, and a samples or resolution key goes into
 * `render_settings` only when the user changed it. Without them (SC-FM-4)
 * the form opens with today's fixed values and sends every one.
 */
import type { CyclesFeatureSet, SceneInfo } from '../../core/services/scene-info.types';
import type { VideoFramerate } from '../../core/services/animation.service';
import { VIDEO_FRAMERATES, sameFramerate } from './render-payload.util';
import type { JobPrefillData } from './job-create-form.types';

/** The manager's `RenderSettings.SAMPLES` (`cycles.samples`) and `RenderSettings.EEVEE_SAMPLES`. */
export const CYCLES_SAMPLES_KEY = 'cycles.samples';
export const EEVEE_SAMPLES_KEY = 'eevee.taa_render_samples';
const RESOLUTION_X_KEY = 'render.resolution_x';
const RESOLUTION_Y_KEY = 'render.resolution_y';
const PERCENTAGE_KEY = 'render.resolution_percentage';

export const NO_SCENE_NOTICE = 'Scene settings could not be read; every value below is sent.';
export const NEGATIVE_FRAME_ERROR = 'Blender frames below 0 are not supported';
/** Blender's highest frame (`Scene.frame_end`'s hard maximum, #645). */
export const MAX_BLENDER_FRAME = 1_048_574;
export const FRAME_TOO_HIGH_ERROR = `Blender frames above ${MAX_BLENDER_FRAME} are not supported`;
export const SCENE_DEFAULT_HINT = 'Scene default';
/** Blender's largest `resolution_percentage`. */
export const MAX_PERCENTAGE = 32767;

/** Today's fixed values (SC-FM-4), also the fallback for a scene value that could not be read. */
export const FIXED_VALUES = {
  renderEngine: 'CYCLES', samples: 128, resolutionX: 1920, resolutionY: 1080,
  resolutionPercentage: 100, frame: 1, startFrame: 1, endFrame: 250, frameStep: 1,
} as const;

const DEFAULT_FRAMERATE: VideoFramerate = 24;
/** Blender's NTSC presets store `fps_base` 1.001 as a 32-bit float. */
const NTSC_FPS_BASE = 1.001;
const FPS_BASE_TOLERANCE = 1e-6;

export interface ScenePrefill {
  renderEngine: string | null;
  samples: number | null;
  featureSet: CyclesFeatureSet;
  resolutionX: number;
  resolutionY: number;
  resolutionPercentage: number;
  frame: number;
  startFrame: number;
  endFrame: number;
  frameStep: number;
}

/** The form values the diff reads. */
export interface SceneDiffValues {
  renderEngine: string | null;
  samples: number | null;
  resolutionX: number | null;
  resolutionY: number | null;
  resolutionPercentage: number | null;
}

/**
 * `plain`: single jobs and untiled animations. `tiled-job`: the 100 %
 * resolution goes in `final_resolution_x`/`_y`, not in `render_settings`.
 * `tiled-animation`: tiled animations.
 */
export type ResolutionMode = 'plain' | 'tiled-job' | 'tiled-animation';

/** The samples key of `engine`; none for Workbench (SC-FM-3). */
export function samplesKey(engine: string | null | undefined): string | null {
  if (engine === 'CYCLES') return CYCLES_SAMPLES_KEY;
  if (engine === 'BLENDER_EEVEE_NEXT') return EEVEE_SAMPLES_KEY;
  return null;
}

/** The scene's samples for `engine`: `null` when unknown, for Workbench, or with no scene. */
export function sceneSamples(info: SceneInfo | null | undefined, engine: string | null | undefined): number | null {
  if (!info) return null;
  if (engine === 'CYCLES') return info.cycles_samples;
  if (engine === 'BLENDER_EEVEE_NEXT') return info.eevee_samples;
  return null;
}

/** The feature set the form shows first: the scene's, else "Scene's own". */
export function prefilledFeatureSet(info: SceneInfo | null | undefined): CyclesFeatureSet {
  return info?.cycles_feature_set ?? 'SCENE';
}

/** The frame of one picture: the scene's current one. A frame below 0 is refused, so then its first one, or 0. */
function pictureFrame(info: SceneInfo | null | undefined): number | null | undefined {
  const current = info?.frame_current;
  return current != null && current < 0 ? Math.max(0, info?.frame_start ?? 0) : current;
}

/** The form's first values: the earlier job's (re-render), else the scene's, else today's fixed ones. */
export function scenePrefill(info: SceneInfo | null | undefined, prefill?: JobPrefillData): ScenePrefill {
  const p: Partial<JobPrefillData> = prefill ?? {};
  const f = FIXED_VALUES;
  const engine = p.renderEngine ?? (info ? info.engine_choice : f.renderEngine);
  return {
    renderEngine: engine,
    samples: p.samples ?? (info ? sceneSamples(info, engine) : f.samples),
    featureSet: p.featureSet && p.featureSet !== 'SCENE' ? p.featureSet : prefilledFeatureSet(info),
    resolutionX: p.resolutionX ?? info?.resolution_x ?? f.resolutionX,
    resolutionY: p.resolutionY ?? info?.resolution_y ?? f.resolutionY,
    resolutionPercentage: p.resolutionPercentage ?? info?.resolution_percentage ?? f.resolutionPercentage,
    frame: p.frame ?? pictureFrame(info) ?? f.frame,
    startFrame: p.startFrame ?? info?.frame_start ?? f.startFrame,
    endFrame: p.endFrame ?? info?.frame_end ?? f.endFrame,
    frameStep: p.frameStep ?? info?.frame_step ?? f.frameStep,
  };
}

/**
 * The samples and resolution keys of `render_settings` (SC-FM-3, SC-FM-4).
 *
 * - Samples: the engine's key, only when the field holds a value that
 *   differs from the scene's (an empty field means "Scene default").
 * - Resolution: X and Y together when either differs; the percentage when it differs.
 * - Tiled renders always send the percentage, and a tiled animation always
 *   sends X and Y: the manager reads a missing percentage as 100 (#397).
 * - With no scene values, every value is sent.
 */
export function sceneRenderSettings(
  v: SceneDiffValues, info: SceneInfo | null | undefined, mode: ResolutionMode,
): Record<string, unknown> {
  const settings: Record<string, unknown> = {};
  const key = samplesKey(v.renderEngine);
  if (key && v.samples != null && (!info || v.samples !== sceneSamples(info, v.renderEngine))) {
    settings[key] = v.samples;
  }
  const always = !info || mode !== 'plain';
  if (mode !== 'tiled-job' && (always || v.resolutionX !== info.resolution_x
      || v.resolutionY !== info.resolution_y)) {
    settings[RESOLUTION_X_KEY] = v.resolutionX;
    settings[RESOLUTION_Y_KEY] = v.resolutionY;
  }
  if (always || v.resolutionPercentage !== info.resolution_percentage) {
    settings[PERCENTAGE_KEY] = v.resolutionPercentage;
  }
  return settings;
}

/**
 * The job's `cycles_feature_set`: `SCENE` unless the user changed the
 * prefilled value of a shown field (SC-FM-3). The field shows only for
 * Cycles on a Blender that still has the setting (below 5.0, #244).
 */
export function featureSetToSend(
  value: CyclesFeatureSet | null | undefined, info: SceneInfo | null | undefined, shown: boolean,
): CyclesFeatureSet {
  if (!shown || !value || value === prefilledFeatureSet(info)) return 'SCENE';
  return value;
}

/** `floor(size × percentage / 100)`, the manager's `tiling.effective_size`. */
export function effectiveSize(size: number, percentage: number): number {
  return Math.floor((size * percentage) / 100);
}

/**
 * The video frame rate from the scene's `fps` / `fps_base`, as a rate the
 * frame-rate select lists: a whole rate (`fps_base` 1), or an NTSC pair
 * (`fps_base` 1.001 with `fps` 24, 30 or 60). Any other rate gives 24 and a note.
 */
export function sceneVideoFramerate(info: SceneInfo | null | undefined): { rate: VideoFramerate; note: string | null } {
  if (!info || info.fps == null || info.fps_base == null) return { rate: DEFAULT_FRAMERATE, note: null };
  const { fps, fps_base: base } = info;
  let rate: VideoFramerate | null = null;
  if (Math.abs(base - 1) < FPS_BASE_TOLERANCE) rate = fps;
  else if (Math.abs(base - NTSC_FPS_BASE) < FPS_BASE_TOLERANCE) rate = [fps * 1000, 1001];
  const listed = rate === null ? undefined : VIDEO_FRAMERATES.find(r => sameFramerate(r.value, rate));
  if (listed) return { rate: listed.value, note: null };
  const shown = Math.round((fps / base) * 1000) / 1000;
  return {
    rate: DEFAULT_FRAMERATE,
    note: `The scene's frame rate is ${shown} fps, which the video frame rates do not include; 24 is selected.`,
  };
}

/** `[major, minor]` of `4.5`, `4.5.16` or `2.77`, as the manager's `parse_version`. */
function parseVersion(text: string | null | undefined): [number, number] | null {
  const match = typeof text === 'string' ? /^(\d+)\.(\d+)/.exec(text.trim()) : null;
  return match ? [Number(match[1]), Number(match[2])] : null;
}

/** The manager's SC-UP-6 refusal text when the scene needs a newer Blender than `series`, else `null`. */
export function sceneVersionError(info: SceneInfo | null | undefined, series: string | null | undefined): string | null {
  const need = parseVersion(info?.min_blender);
  const have = parseVersion(series);
  if (!need || !have) return null;
  const newer = need[0] > have[0] || (need[0] === have[0] && need[1] > have[1]);
  return newer ? `This scene needs Blender ${info!.min_blender} or newer; the job uses ${series}.` : null;
}

/** The engine warning when the scene's engine is one Sethlans does not render (SC-FM-2), else `null`. */
export function unknownEngineNote(info: SceneInfo | null | undefined): string | null {
  if (!info || info.engine_choice !== null) return null;
  return `The scene uses render engine '${info.engine ?? ''}', which Sethlans does not render.`;
}
