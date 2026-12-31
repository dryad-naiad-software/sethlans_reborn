// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { AbstractControl } from '@angular/forms';

/**
 * For a value the server may refuse. The returned function marks the value the
 * control holds now as refused; the message stays with that value, also when the
 * field is shown again, and goes when the value changes.
 */
export function refusable(control: AbstractControl): (message: string) => void {
  let refused: { value: unknown; message: string } | null = null;
  control.addValidators(current => refused && current.value === refused.value ? { server: refused.message } : null);
  return message => {
    refused = { value: control.value, message };
    control.updateValueAndValidity();
    control.markAsTouched();
  };
}
