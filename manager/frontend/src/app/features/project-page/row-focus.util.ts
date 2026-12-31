// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ElementRef, inject } from '@angular/core';
import { focusKeeper } from '../../shared/keep-focus.util';

/**
 * For a table whose rows lose a button once it has done its work. Call the returned function just before the new
 * rows are applied. When the button with the focus has then gone, the focus goes to the next one of its kind (at
 * the same place or below, else the first), and without one to `otherwise`. Both are selectors; injection context only.
 */
export function rowFocusKeeper(button: string, otherwise: string): () => void {
  const host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  const rows = (): HTMLElement[] => Array.from(host.querySelectorAll<HTMLElement>('tbody tr'));
  let from = 0;
  const keep = focusKeeper(() => new ElementRef(host.querySelector<HTMLElement>(otherwise) ?? host), () => {
    const next = rows().slice(from).map(row => row.querySelector<HTMLElement>(button)).find(found => found);
    return next ?? host.querySelector<HTMLElement>(button) ?? undefined;
  });
  return () => {
    from = Math.max(0, rows().findIndex(row => row.contains(document.activeElement)));
    keep();
  };
}
