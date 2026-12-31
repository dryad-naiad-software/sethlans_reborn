// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { DOCUMENT, Injectable, inject, signal } from '@angular/core';

/** Follow the system's setting, or always light, or always dark. */
export type ThemeChoice = 'system' | 'light' | 'dark';

/** Where the choice is kept in this browser; `public/theme-init.js` reads the same key at page start. */
export const THEME_KEY = 'sethlans-theme';

/**
 * Light or dark. Every colour is a `light-dark()` token, so the `color-scheme` of the page is all
 * there is to set; without a choice the style sheet's `light dark` follows the system.
 */
@Injectable({ providedIn: 'root' })
export class ThemeService {
  private readonly document = inject(DOCUMENT);
  private readonly current = signal<ThemeChoice>(this.stored());

  readonly choice = this.current.asReadonly();

  choose(choice: ThemeChoice): void {
    this.current.set(choice);
    this.document.documentElement.style.colorScheme = choice === 'system' ? '' : choice;
    try {
      this.document.defaultView?.localStorage.setItem(THEME_KEY, choice);
    } catch {
      // No storage in this browser: the choice holds until the page is closed.
    }
  }

  /** The kept choice; a value nobody could have chosen counts as "follow the system". */
  private stored(): ThemeChoice {
    try {
      const value = this.document.defaultView?.localStorage.getItem(THEME_KEY);
      return value === 'light' || value === 'dark' ? value : 'system';
    } catch {
      return 'system';
    }
  }
}
