// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/**
 * Validators and error texts of the job create form. Blender takes only
 * whole numbers for samples, resolution and scale, within its own ranges
 * (Blender scenes spec, SC-RD-6 table): a value outside them ends the
 * render in an error on the worker.
 */
import { AbstractControl, FormGroupDirective, NgForm, ValidationErrors, ValidatorFn, Validators } from '@angular/forms';
import { ErrorStateMatcher } from '@angular/material/core';
import { MAX_BLENDER_FRAME, MAX_PERCENTAGE } from './scene-prefill.util';

/** Blender's smallest and largest `resolution_x` / `resolution_y`. */
export const MIN_RESOLUTION = 4;
export const MAX_RESOLUTION = 65536;
/** Blender's largest Cycles `samples` (1 << 24). */
export const MAX_CYCLES_SAMPLES = 16_777_216;
/** Blender's largest Eevee `taa_render_samples` (RNA range 1 to INT_MAX). */
export const MAX_EEVEE_SAMPLES = 2_147_483_647;

/** A whole number; an empty value passes (`required` decides about it). */
export const integerValidator: ValidatorFn = (c: AbstractControl): ValidationErrors | null =>
  c.value === null || c.value === undefined || c.value === '' || Number.isInteger(c.value) ? null : { integer: true };

/** The resolution X / Y validators. */
export const RESOLUTION_VALIDATORS = [
  Validators.required, integerValidator, Validators.min(MIN_RESOLUTION), Validators.max(MAX_RESOLUTION),
];

/** The Scale % validators. */
export const PERCENTAGE_VALIDATORS = [
  Validators.required, integerValidator, Validators.min(1), Validators.max(MAX_PERCENTAGE),
];

/** The frame / start frame / end frame validators (SC-UP-7, #645). */
export const FRAME_VALIDATORS = [Validators.required, Validators.min(0), Validators.max(MAX_BLENDER_FRAME)];

/** The samples validators for `engine`; `required` only when every value is sent (no scene values). */
export function samplesValidators(engine: string | null | undefined, required: boolean): ValidatorFn[] {
  const max = engine === 'BLENDER_EEVEE_NEXT' ? MAX_EEVEE_SAMPLES : MAX_CYCLES_SAMPLES;
  const validators = [integerValidator, Validators.min(1), Validators.max(max)];
  return required ? [Validators.required, ...validators] : validators;
}

/** End frame at or after start frame; skipped while either control is disabled (not an animation). */
export function frameRangeValidator(g: AbstractControl): ValidationErrors | null {
  const start = g.get('startFrame'), end = g.get('endFrame');
  if (!start || !end || start.disabled || end.disabled) return null;
  const s = start.value, e = end.value;
  return s != null && e != null && e < s ? { endFrameBeforeStart: true } : null;
}

/**
 * For the End Frame input: the range error sits on the group, so Material
 * would not show it (#649). It counts once either frame field was touched
 * and the start frame has no error of its own to show first.
 */
export class EndFrameErrorStateMatcher extends ErrorStateMatcher {
  override isErrorState(control: AbstractControl | null, form: FormGroupDirective | NgForm | null): boolean {
    if (super.isErrorState(control, form)) return true;
    const group = control?.parent, start = group?.get('startFrame');
    return !!group?.hasError('endFrameBeforeStart') && !!start?.valid && (start.touched || !!control?.touched);
  }
}

/** The first error of a number field as text, or '' when it has none. */
export function numberErrorText(c: AbstractControl | null): string {
  const errors = c?.errors;
  if (!errors) return '';
  if (errors['required']) return 'Required';
  if (errors['integer']) return 'Whole numbers only';
  if (errors['min']) return `At least ${errors['min'].min}`;
  if (errors['max']) return `At most ${errors['max'].max}`;
  return 'Invalid value';
}
