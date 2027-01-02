// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/**
 * Size and samples as choices over the form's numbers: "as in the scene", a
 * preset size, or another one. The numbers are what is sent; the choice is only
 * how they are shown, except that "other" stays open once it was chosen.
 */
import { RESOLUTION_PRESETS, findPresetByXY } from '../projects/resolution-presets';
import { effectiveSize, sceneSamples } from '../projects/scene-prefill.util';
import { RenderForm } from './render-form';

export const SCENE_CHOICE = 'scene';
export const OTHER_CHOICE = 'other';

export interface Size {
  x: number;
  y: number;
  percentage: number;
}

/** The scene's own size; `null` when there is none. */
export function sceneSize(model: RenderForm): Size | null {
  const scene = model.scene;
  if (!scene || scene.resolution_x == null || scene.resolution_y == null) return null;
  return { x: scene.resolution_x, y: scene.resolution_y, percentage: scene.resolution_percentage ?? 100 };
}

/** `640 x 360`: the size the render ends up with; '' while a number is missing. */
export function sizeText(x: number | null, y: number | null, percentage: number | null): string {
  if (typeof x !== 'number' || typeof y !== 'number' || typeof percentage !== 'number') return '';
  return `${effectiveSize(x, percentage)} x ${effectiveSize(y, percentage)}`;
}

export function finalSizeText(model: RenderForm): string {
  const v = model.form.getRawValue();
  return sizeText(v.resolutionX, v.resolutionY, v.resolutionPercentage);
}

/** `scene`, the id of a preset, or `other`. A number with a mistake is never hidden behind a choice. */
export function sizeChoice(model: RenderForm): string {
  const { resolutionX: x, resolutionY: y, resolutionPercentage: percentage } = model.form.controls;
  if (model.sizeOther || x.invalid || y.invalid || percentage.invalid) return OTHER_CHOICE;
  const own = sceneSize(model);
  if (own && x.value === own.x && y.value === own.y && percentage.value === own.percentage) return SCENE_CHOICE;
  const preset = percentage.value === 100 ? findPresetByXY(x.value!, y.value!) : null;
  return preset?.id ?? OTHER_CHOICE;
}

/** A preset is that size: its scale is 100 %. "Other" keeps the numbers that are there. */
export function chooseSize(model: RenderForm, choice: string): void {
  model.sizeOther = choice === OTHER_CHOICE;
  const preset = RESOLUTION_PRESETS.find(p => p.id === choice);
  const size = choice === SCENE_CHOICE ? sceneSize(model) : preset ? { x: preset.x, y: preset.y, percentage: 100 } : null;
  if (size) {
    model.form.patchValue({ resolutionX: size.x, resolutionY: size.y, resolutionPercentage: size.percentage });
    // All three were chosen, also one that had that number before.
    const { resolutionX, resolutionY, resolutionPercentage } = model.form.controls;
    for (const control of [resolutionX, resolutionY, resolutionPercentage]) control.markAsDirty();
  }
}

/** The scene's samples for the chosen engine; `null` when the read did not get them. */
export function ownSamples(model: RenderForm): number | null {
  return sceneSamples(model.scene, model.form.controls.renderEngine.value);
}

/** Whether the render takes the scene's samples or another number. Without scene values there is no choice. */
export function samplesChoice(model: RenderForm): 'scene' | 'other' {
  const samples = model.form.controls.samples;
  if (model.samplesOther || samples.invalid) return OTHER_CHOICE;
  return samples.value == null || samples.value === ownSamples(model) ? SCENE_CHOICE : OTHER_CHOICE;
}

export function chooseSamples(model: RenderForm, choice: 'scene' | 'other'): void {
  model.samplesOther = choice === OTHER_CHOICE;
  if (choice === SCENE_CHOICE) model.form.controls.samples.setValue(ownSamples(model));
}
