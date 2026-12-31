// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** What the page of a sequence render says in words: group lines, what is missing, refusals. */

import { priorityLabel } from '../../core/services/priority.util';
import { sequenceErrorText } from '../../core/services/sequence.service';
import { VIDEO_PRESETS } from '../projects/render-payload.util';
import { SequenceForm } from './sequence-form';

export type SequenceGroup = 'what' | 'size' | 'video' | 'quality' | 'machines';

export const SEQUENCE_TITLES: Record<SequenceGroup, string> = {
  what: 'What to render', size: 'Size and pictures', video: 'Video and sound', quality: 'Quality', machines: 'Machines',
};

const FIELD_GROUPS: Record<string, SequenceGroup> = {
  asset: 'what', map: 'what', sequence: 'what', preset: 'what', shots: 'what', frame_start: 'what', frame_end: 'what',
  resolution_x: 'size', resolution_y: 'size', frame_format: 'size', video_settings: 'video', sound: 'video',
  merge_sound: 'video', draft: 'quality', priority: 'machines',
};

const FIELD_LABELS: Record<string, string> = {
  asset: 'Unreal project file', map: 'Map', sequence: 'Level sequence', preset: 'Movie Render Queue preset',
  shots: 'Shots', frame_start: 'First frame', frame_end: 'Last frame', resolution_x: 'Width', resolution_y: 'Height',
  frame_format: 'Picture format', video_settings: 'Video', sound: 'Sound', merge_sound: 'Sound in the videos',
  draft: 'Draft', priority: 'Priority',
};

export function groupText(model: SequenceForm, group: SequenceGroup): string {
  const v = model.values();
  if (group === 'size') {
    const preset = model.presetSize();
    const size = v.resolutionX && v.resolutionY ? `${v.resolutionX} x ${v.resolutionY}`
      : `the preset's size${preset ? ` (${preset})` : ''}`;
    return `${size}, ${v.frameFormat} pictures`;
  }
  if (group === 'video') {
    const video = v.frameFormat === 'PNG' && v.videoPreset ? `${VIDEO_PRESETS[v.videoPreset].label} video` : 'no video';
    const sound = !v.sound || model.facts()?.can_sound === false ? 'no sound'
      : v.mergeSound && model.canMerge() ? 'sound, merged into the videos' : 'sound';
    return `${video}, ${sound}`;
  }
  if (group === 'quality') return v.draft ? 'draft: quicker, lower quality' : 'as the preset says';
  if (group === 'machines') return `${priorityLabel(v.priority ?? 1).toLowerCase()} priority`;
  return '';
}

/** The group of a message from `SequenceForm.problems()`. */
export function problemGroup(problem: string): SequenceGroup {
  if (/samples|Screen/.test(problem)) return 'quality';
  if (/Video|Width|Height/.test(problem)) return 'size';
  return 'what';
}

/** The groups holding a number that cannot be sent. */
export function invalidGroups(model: SequenceForm): SequenceGroup[] {
  const c = model.form.controls;
  const v = model.values();
  const groups = model.problems().map(problemGroup);
  if (c.resolutionX.invalid || c.resolutionY.invalid || (v.resolutionX === null) !== (v.resolutionY === null)) {
    groups.push('size');
  }
  if (v.draft && (c.temporalSamples.invalid || c.spatialSamples.invalid || c.screenPercentage.invalid)) {
    groups.push('quality');
  }
  return groups;
}

/** What keeps the render from starting, in words; '' when nothing does. */
export function needsText(model: SequenceForm): string {
  const c = model.form.controls;
  const v = model.values();
  const needed: string[] = [];
  for (const [control, name] of [[c.map, 'the map'], [c.sequence, 'the level sequence'],
    [c.preset, 'the Movie Render Queue preset']] as const) {
    if (!control.value.trim()) needed.push(name);
    else if (control.invalid) needed.push(`another value for ${name}`);
  }
  if ((v.selection as string) === '') needed.push('which frames');
  if (v.selection === 'shots' && !model.shots.length) needed.push('at least one ticked shot');
  if (v.selection === 'range') {
    if (v.frameStart === null || v.frameEnd === null || c.frameStart.invalid || c.frameEnd.invalid) {
      needed.push('a first and a last frame');
    } else if (v.frameStart > v.frameEnd) needed.push('a last frame that is not before the first');
  }
  if ((v.resolutionX === null) !== (v.resolutionY === null)) needed.push('both width and height, or neither');
  if (c.resolutionX.invalid || c.resolutionY.invalid) needed.push('a width and height from 64 to 16384');
  if (v.draft && (c.temporalSamples.invalid || c.spatialSamples.invalid)) needed.push('samples of at least 1');
  if (v.draft && c.screenPercentage.invalid) needed.push('a screen percentage from 10 to 100');
  const missing = needed.length ? `Still needed: ${needed.join(', ')}.` : '';
  return [missing, ...model.problems()].filter(Boolean).join(' ');
}

export function sequenceStartText(model: SequenceForm): string {
  const v = model.values();
  const count = (n: number, one: string) => `Start rendering ${n} ${n === 1 ? one : `${one}s`}`;
  if (v.selection === 'shots' && model.shots.length) return count(model.shots.length, 'shot');
  if (v.selection === 'range' && v.frameStart !== null && v.frameEnd !== null && v.frameEnd >= v.frameStart) {
    return count(v.frameEnd - v.frameStart + 1, 'frame');
  }
  return 'Start rendering the sequence';
}

export interface SequenceRefusal {
  group: SequenceGroup;
  message: string;
}

/** Puts a refusal of the manager at its field, and says where it belongs. */
export function placeSequenceRefusal(model: SequenceForm, error: unknown): SequenceRefusal {
  const body = (error as { error?: unknown } | null)?.error;
  const record = body && typeof body === 'object' ? body as Record<string, unknown> : {};
  const key = Object.keys(record).find(name => name in FIELD_GROUPS);
  if (!key) return { group: 'what', message: sequenceErrorText(error, 'The render could not be started') };
  const value = record[key];
  const text = Array.isArray(value) ? value.join(' ') : String(value);
  if (key === 'map' || key === 'sequence' || key === 'preset') model.refuse[key](text);
  return { group: FIELD_GROUPS[key], message: `${FIELD_LABELS[key]}: ${text}` };
}
