// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { signal } from '@angular/core';
import { MonoTypeOperatorFunction, defer, finalize, tap } from 'rxjs';
import { isForbidden, refusalText } from '../../core/services/refusal-text.util';

/** What a setting says about its last change: it is being saved, it was saved, or why not. */
export class SaveState {
  readonly saving = signal(false);
  readonly saved = signal(false);
  readonly failed = signal('');

  /** Follows the call that saves the change. */
  follow<T>(): MonoTypeOperatorFunction<T> {
    return call => defer(() => {
      this.clear();
      this.saving.set(true);
      return call;
    }).pipe(
      tap({
        next: () => this.saved.set(true),
        // The interceptor already says what a 403 means.
        error: err => this.failed.set(isForbidden(err) ? '' : refusalText(err, 'This could not be saved. Try again.')),
      }),
      finalize(() => this.saving.set(false)),
    );
  }

  clear(): void {
    this.saved.set(false);
    this.failed.set('');
  }
}
