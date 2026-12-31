// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ElementRef, Injector, afterNextRender, inject } from '@angular/core';

/**
 * For a page whose answers may take away the element with the focus: a card that leaves its list, or a button
 * that has done its work. Call the returned function just before such a change is applied. When the focused
 * element of this component has then gone, the focus goes to the heading (which needs `tabindex="-1"`),
 * without scrolling a page that somebody reads. `instead` may name a better place, which is scrolled into view.
 * Injection context only.
 */
export function focusKeeper(heading: () => ElementRef<HTMLElement>, instead?: () => HTMLElement | undefined): () => void {
  const host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  const injector = inject(Injector);
  return () => {
    if (!host.contains(document.activeElement)) return;
    afterNextRender(() => {
      if (document.activeElement !== document.body) return;
      const better = instead?.();
      if (better) better.focus();
      else heading().nativeElement.focus({ preventScroll: true });
    }, { injector });
  };
}
