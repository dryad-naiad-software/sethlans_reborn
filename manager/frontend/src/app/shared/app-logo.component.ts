// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component } from '@angular/core';

/**
 * The logo on a page outside the menu (sign in, sign up, setup): the white picture used as a
 * stencil for the text colour, so it is dark on a light page and white on a dark one.
 */
@Component({
  selector: 'app-logo',
  standalone: true,
  template: '',
  host: { role: 'img', 'aria-label': 'Sethlans' },
  styles: [`
    :host {
      display: block; width: 140px; height: 28px; background: var(--ink);
      mask: url('/logo-white.png') center / contain no-repeat;
    }
    @media (forced-colors: active) { :host { forced-color-adjust: none; background: CanvasText; } }
  `],
})
export class AppLogoComponent {}
