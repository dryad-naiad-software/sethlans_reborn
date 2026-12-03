// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { FormControl, FormGroup, ValidatorFn } from '@angular/forms';
import {
  PERCENTAGE_VALIDATORS, RESOLUTION_VALIDATORS, frameRangeValidator, numberErrorText, samplesValidators,
} from './job-create-form.validators';

/**
 * Blender scenes SC-FM-2 with the SC-RD-6 ranges: whole numbers only, within Blender's own
 * ranges (SC-RD-6 table); a value outside them fails the render on the worker.
 */

function errorsOf(value: unknown, validators: ValidatorFn[]): string[] {
  return Object.keys(new FormControl(value, validators).errors ?? {});
}

describe('job-create-form validators (SC-FM-2, SC-RD-6 ranges)', () => {
  const cases: [string, ValidatorFn[], unknown, string[]][] = [
    ['resolution 4', RESOLUTION_VALIDATORS, 4, []],
    ['resolution 3', RESOLUTION_VALIDATORS, 3, ['min']],
    ['resolution 65536', RESOLUTION_VALIDATORS, 65536, []],
    ['resolution 65537', RESOLUTION_VALIDATORS, 65537, ['max']],
    ['resolution 1920.5', RESOLUTION_VALIDATORS, 1920.5, ['integer']],
    ['Scale % 32767', PERCENTAGE_VALIDATORS, 32767, []],
    ['Scale % 32768', PERCENTAGE_VALIDATORS, 32768, ['max']],
    ['Cycles samples 16,777,216', samplesValidators('CYCLES', false), 16_777_216, []],
    ['Cycles samples 16,777,217', samplesValidators('CYCLES', false), 16_777_217, ['max']],
    ['Eevee samples 2,147,483,647', samplesValidators('BLENDER_EEVEE_NEXT', false), 2_147_483_647, []],
    ['Eevee samples 2,147,483,648', samplesValidators('BLENDER_EEVEE_NEXT', false), 2_147_483_648, ['max']],
    ['empty samples with scene values (scene default)', samplesValidators('CYCLES', false), null, []],
    ['empty samples without scene values', samplesValidators('CYCLES', true), null, ['required']],
  ];
  for (const [label, validators, value, expected] of cases) {
    it(`${expected.length ? 'refuses' : 'accepts'} ${label}`, () => {
      expect(errorsOf(value, validators)).toEqual(expected);
    });
  }

  const texts: [string, ValidatorFn[], unknown, string][] = [
    ['no error', RESOLUTION_VALIDATORS, 1920, ''],
    ['required', RESOLUTION_VALIDATORS, null, 'Required'],
    ['integer', RESOLUTION_VALIDATORS, 1.5, 'Whole numbers only'],
    ['min', RESOLUTION_VALIDATORS, 3, 'At least 4'],
    ['max', PERCENTAGE_VALIDATORS, 40000, 'At most 32767'],
  ];
  for (const [label, validators, value, expected] of texts) {
    it(`numberErrorText gives "${expected}" for ${label}`, () => {
      expect(numberErrorText(new FormControl(value, validators))).toBe(expected);
    });
  }
});

/** SC-FM-5: the frame range counts only while the animation fields are shown (enabled). */
describe('frameRangeValidator (SC-FM-5)', () => {
  function group(disabled: boolean): FormGroup {
    const g = new FormGroup({ startFrame: new FormControl(10), endFrame: new FormControl(5) },
      { validators: [frameRangeValidator] });
    if (disabled) g.controls.endFrame.disable();
    return g;
  }

  it('refuses an end frame before the start frame', () => {
    expect(group(false).hasError('endFrameBeforeStart')).toBeTrue();
  });

  it('skips the check while a frame control is disabled', () => {
    expect(group(true).errors).toBeNull();
  });
});
