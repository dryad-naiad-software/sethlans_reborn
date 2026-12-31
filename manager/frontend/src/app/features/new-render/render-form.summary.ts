// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** What the two ways show about a render in words: groups, their one-line summaries, steps and refusals. */

import { priorityLabel } from '../../core/services/priority.util';
import {
  ANIMATION_TILING_OPTIONS, OUTPUT_FORMATS, RENDER_DEVICES, RENDER_ENGINES, framerateText,
} from '../projects/render-payload.util';
import { parseJobCreateError } from '../projects/job-create-form.errors';
import { RenderForm } from './render-form';

export type GroupId = 'scene' | 'what' | 'quality' | 'files' | 'machines';
export type StepId = 'scene' | 'what' | 'quality' | 'video' | 'check';

export const GROUP_TITLES: Record<GroupId, string> = {
  scene: 'Scene', what: 'What to render', quality: 'Size and quality', files: 'Files and video', machines: 'Machines',
};

const GROUP_CONTROLS: Record<Exclude<GroupId, 'scene'>, readonly string[]> = {
  what: ['name', 'frame', 'startFrame', 'endFrame', 'frameStep', 'tilingConfig', 'animTilingConfig'],
  quality: ['samples', 'resolutionX', 'resolutionY', 'resolutionPercentage', 'renderEngine', 'featureSet'],
  files: ['outputFormat', 'jpegQuality', 'colorDepth', 'videoCrf'],
  machines: ['priority', 'renderDevice'],
};

export function groupInvalid(model: RenderForm, group: Exclude<GroupId, 'scene'>): boolean {
  if (group === 'what' && model.form.hasError('endFrameBeforeStart')) return true;
  return GROUP_CONTROLS[group].some(name => !!model.form.get(name)?.invalid);
}

export function touchGroup(model: RenderForm, group: Exclude<GroupId, 'scene'>): void {
  for (const name of GROUP_CONTROLS[group]) model.form.get(name)?.markAsTouched();
}

export function stepsFor(model: RenderForm | null): StepId[] {
  return model && model.renderType !== 'animation'
    ? ['scene', 'what', 'quality', 'check'] : ['scene', 'what', 'quality', 'video', 'check'];
}

export const STEP_TITLES: Record<StepId, string> = {
  scene: 'Scene', what: 'What to render', quality: 'Quality', video: 'Video', check: 'Check and start',
};

export const STEP_GROUPS: Record<Exclude<StepId, 'scene' | 'check'>, 'what' | 'quality' | 'files'> = {
  what: 'what', quality: 'quality', video: 'files',
};

const label = (options: readonly { value: string; label: string }[], value: string | null) =>
  options.find(o => o.value === value)?.label ?? value ?? '';

function whatText(model: RenderForm): string {
  const v = model.form.getRawValue();
  const name = v.name ? `, named "${v.name}"` : '';
  if (model.renderType === 'tiled') return `One large picture, split ${v.tilingConfig}${name}`;
  if (model.renderType === 'single') return `One picture, frame ${v.frame ?? '?'}${name}`;
  const step = v.frameStep === 1 ? '' : `, every ${v.frameStep} frames`;
  const tiles = v.animTilingConfig === 'NONE' ? '' : `, each frame split ${label(ANIMATION_TILING_OPTIONS, v.animTilingConfig)}`;
  return `Animation, frames ${v.startFrame} to ${v.endFrame}${step}${tiles}${name}`;
}

function qualityText(model: RenderForm): string {
  const v = model.form.getRawValue();
  const scale = v.resolutionPercentage === 100 ? '' : ` at ${v.resolutionPercentage} %`;
  const samples = v.renderEngine === 'WORKBENCH' ? []
    : [v.samples == null || (model.scene && v.samples === model.start.samples)
      ? 'samples as in the scene' : `${v.samples} samples`];
  return [`${v.resolutionX} x ${v.resolutionY}${scale}`, ...samples, label(RENDER_ENGINES, v.renderEngine)].join(', ');
}

function filesText(model: RenderForm): string {
  const v = model.form.getRawValue();
  const extra = v.outputFormat === 'JPEG' ? ` (quality ${v.jpegQuality})`
    : v.outputFormat?.startsWith('OPEN_EXR') ? ` (${v.colorDepth}-bit)` : '';
  const files = `${label(OUTPUT_FORMATS, v.outputFormat)}${extra} ${model.renderType === 'animation' ? 'frames' : 'picture'}`;
  if (model.renderType !== 'animation') return files;
  return v.generateVideo
    ? `${files}, plus a ${v.videoContainer?.toUpperCase()} video at ${framerateText(v.videoFramerate)} frames a second`
    : `${files}, no video`;
}

function machinesText(model: RenderForm): string {
  const v = model.form.getRawValue();
  const device = v.renderDevice === 'GPU' ? 'graphics cards only'
    : v.renderDevice === 'CPU' ? 'processors only' : 'graphics cards or processors';
  return `${device}, ${priorityLabel(v.priority).toLowerCase()} priority`;
}

export function groupText(model: RenderForm, group: Exclude<GroupId, 'scene'>): string {
  return { what: whatText, quality: qualityText, files: filesText, machines: machinesText }[group](model);
}

/** Settings guided does not show that are not as the form opened; they stay and are sent. */
export function advancedOnly(model: RenderForm): string[] {
  const v = model.form.getRawValue();
  const found: string[] = [];
  if (v.renderEngine !== model.start.renderEngine) found.push(`engine ${label(RENDER_ENGINES, v.renderEngine)}`);
  if (v.renderDevice !== 'ANY') found.push(`device ${label(RENDER_DEVICES, v.renderDevice)}`);
  if (model.featureSetShown && v.featureSet !== model.start.featureSet) found.push('Cycles feature set');
  if (model.renderType === 'animation' && v.animTilingConfig !== 'NONE') found.push(`frames split ${v.animTilingConfig}`);
  if (v.outputFormat !== 'PNG') found.push(`file type ${label(OUTPUT_FORMATS, v.outputFormat)}`);
  if (v.priority !== 1) found.push(`priority ${priorityLabel(v.priority)}`);
  return found;
}

export function startText(model: RenderForm): string {
  const count = model.frameCount;
  if (model.renderType !== 'animation') return 'Start rendering the picture';
  return count ? `Start rendering ${count} ${count === 1 ? 'frame' : 'frames'}` : 'Start rendering';
}

export interface Refusal {
  group: GroupId;
  message: string;
}

/** Where a refusal of the server belongs, and its text. */
export function placeRefusal(body: Record<string, unknown> | undefined): Refusal {
  const message = parseJobCreateError(body);
  const has = (...keys: string[]) => keys.some(key => body?.[key] !== undefined);
  const group: GroupId = has('asset_id') ? 'scene'
    : has('video_settings') ? 'files'
      : has('priority') || body?.['code'] === 'priority_admin_only' ? 'machines'
        : has('render_settings', 'cycles_feature_set', 'render_engine', 'final_resolution_x', 'final_resolution_y')
          ? 'quality' : 'what';
  return { group, message };
}
