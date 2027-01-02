// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Injector, Signal, afterNextRender, effect, inject, untracked } from '@angular/core';
import { StepRefusal } from './phone-code-text.util';

/** The cursor into a field, with what is typed there selected, so that the next try replaces it. */
export function selectField(field: HTMLInputElement | undefined): void {
  field?.focus();
  field?.select();
}

/** After each refusal: the cursor into the field it is about. Injection context only. */
export function selectRefused(refusal: Signal<StepRefusal | null>, field: (refusal: StepRefusal) => HTMLInputElement | undefined): void {
  const injector = inject(Injector);
  effect(() => {
    const now = refusal();
    if (now) untracked(() => afterNextRender(() => selectField(field(now)), { injector }));
  });
}
