// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** What a person entered in a render's form, and how it goes into a new form once the scene could be read. */
import { AbstractControl } from '@angular/forms';
import { RenderForm } from './render-form';

const KIND = 'renderType';
/** One choice: width and height mean another size at another scale. */
const SIZE = ['resolutionX', 'resolutionY', 'resolutionPercentage'] as const;
/** Set by the video preset, not by the person. */
const OF_PRESET = ['videoContainer', 'videoCodec', 'videoCrf'];

/** The names of the fields a person changed; a size counts whole, and a typed frame means one picture. */
export function enteredFields(model: RenderForm): string[] {
  const names = Object.entries(model.form.controls).filter(([, control]) => control.dirty).map(([name]) => name);
  if (SIZE.some(name => names.includes(name))) names.push(...SIZE.filter(name => !names.includes(name)));
  const kind = model.kindChosen || (model.renderType === 'single' && model.form.controls.frame.dirty);
  return kind ? [KIND, ...names] : names;
}

export function markEntered(model: RenderForm, names: readonly string[]): void {
  model.kindChosen = names.includes(KIND);
  for (const name of names) model.form.get(name)?.markAsDirty();
}

/** The old form's entries in the new one. What cannot be right there keeps the new form's value. */
export function keepEntered(model: RenderForm, old: RenderForm): void {
  const names = enteredFields(old);
  const c = model.form.controls;
  if (names.includes(KIND)) model.renderType = old.renderType;
  if (names.includes('renderEngine')) {
    c.renderEngine.setValue(old.form.controls.renderEngine.value);
    model.onEngineChange(); // the scene's samples for that engine, unless others were entered
  }
  markEntered(model, names);
  for (const name of names.includes('videoPreset') ? [...names, ...OF_PRESET] : names) {
    const control: AbstractControl | null = model.form.get(name);
    if (!control) continue;
    const own: unknown = control.value;
    control.setValue(old.form.get(name)!.value);
    // Asked directly: a disabled control has no errors. A wrong name was never the scene's to replace.
    if (name !== 'name' && control.validator?.(control)) backTo(control, own);
  }
  // One wrong number: the scene's whole size.
  if (names.includes('resolutionX') && SIZE.some(name => c[name].pristine)) {
    for (const name of SIZE) backTo(c[name], model.start[name]);
  }
  const { startFrame, endFrame } = c;
  if (endFrame.value! < startFrame.value!) {
    backTo(startFrame, model.start.startFrame);
    backTo(endFrame, model.start.endFrame);
  }
  model.sizeOther = old.sizeOther;
  // The video section closes these itself, but only when it opens.
  for (const name of ['generateVideo', ...OF_PRESET]) {
    if (old.form.get(name)!.disabled) model.form.get(name)!.disable({ emitEvent: false });
  }
  model.syncFrames();
  model.resetFormatIfNeeded();
}

function backTo(control: AbstractControl, value: unknown): void {
  control.setValue(value);
  control.markAsPristine();
}
