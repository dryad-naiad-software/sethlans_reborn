// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { BreakpointObserver } from '@angular/cdk/layout';
import { Injectable, Signal, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { map } from 'rxjs';

/** From here on the menu stands beside the page. */
export const WIDE_QUERY = '(min-width: 960px)';
/** Below 600 px: a phone. */
export const PHONE_QUERY = '(max-width: 599.98px)';

/** How wide the window is, as the few steps the layout knows. */
@Injectable({ providedIn: 'root' })
export class ViewportService {
  private readonly observer = inject(BreakpointObserver);

  readonly wide = this.matches(WIDE_QUERY);
  readonly phone = this.matches(PHONE_QUERY);

  private matches(query: string): Signal<boolean> {
    return toSignal(this.observer.observe(query).pipe(map(state => state.matches)),
      { initialValue: this.observer.isMatched(query) });
  }
}
