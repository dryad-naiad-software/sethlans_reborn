// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { signal } from '@angular/core';
import { MonoTypeOperatorFunction, defer, finalize } from 'rxjs';

/** The rows of a list with a call under way, by id: what can be done with them waits meanwhile. */
export class Running<K> {
  private readonly ids = signal<ReadonlySet<K>>(new Set());

  has(id: K): boolean { return this.ids().has(id); }

  /** Marks the row from the moment the call starts until it has ended, however it ends. */
  during<T>(id: K): MonoTypeOperatorFunction<T> {
    return call => defer(() => {
      this.mark(id, true);
      return call;
    }).pipe(finalize(() => this.mark(id, false)));
  }

  private mark(id: K, on: boolean): void {
    this.ids.update(ids => {
      const next = new Set(ids);
      if (on) next.add(id); else next.delete(id);
      return next;
    });
  }
}
