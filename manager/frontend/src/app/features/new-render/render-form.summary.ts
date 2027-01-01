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
import { finalSizeText, ownSamples } from './size-choice.util';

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
  const own = v.samples == null || (model.scene && v.samples === ownSamples(model));
  const samples = v.renderEngine === 'WORKBENCH' ? [] : [own ? 'samples as in the scene' : `${v.samples} samples`];
  return [finalSizeText(model), ...samples, label(RENDER_ENGINES, v.renderEngine)].join(', ');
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

/** The fields a refusal is about: it is out of date once one of them changes. */
export function refusedFields(body: Record<string, unknown> | undefined, group: GroupId): readonly string[] {
  if (body?.['name'] !== undefined) return ['name'];
  if (body?.['priority'] !== undefined) return ['priority'];
  return group === 'scene' ? [] : GROUP_CONTROLS[group];
}

const FIELD_NAMES: Record<string, string> = {
  name: 'a render name of 4 to 40 characters', frame: 'a frame number', startFrame: 'the first frame',
  endFrame: 'the last frame', frameStep: 'a step of at least 1 frame', samples: 'the number of samples',
  resolutionX: 'the width', resolutionY: 'the height', resolutionPercentage: 'the scale',
  jpegQuality: 'a JPEG quality from 1 to 100', videoCrf: 'a video quality (CRF) from 0 to 51',
  renderEngine: 'the engine',
};

/** What a group still needs, in words; '' when nothing does. */
export function missingText(model: RenderForm, group: Exclude<GroupId, 'scene'>): string {
  const names = GROUP_CONTROLS[group].filter(name => model.form.get(name)?.invalid).map(name => {
    const refused = model.form.get(name)?.errors?.['server'] as string | undefined;
    return refused ? `another ${name === 'name' ? 'render name' : 'value'}` : FIELD_NAMES[name] ?? name;
  });
  // A frame that is asked for anyway has to be changed first.
  const { startFrame, endFrame } = model.form.controls;
  if (group === 'what' && model.form.hasError('endFrameBeforeStart') && startFrame.valid && endFrame.valid) {
    names.push('a last frame that is not before the first');
  }
  return names.length ? `Still needed: ${names.join(', ')}.` : '';
}

export function formMissingText(model: RenderForm): string {
  return (['what', 'quality', 'files', 'machines'] as const).map(group => missingText(model, group)).filter(Boolean)
    .join(' ').replace(/\. Still needed: /g, ', ');
}
