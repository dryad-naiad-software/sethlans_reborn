// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject } from '@angular/core';
import { ThemeChoice, ThemeService } from '../core/services/theme.service';

/** System, Light or Dark: one row of radio buttons in the menu. */
@Component({
  selector: 'app-theme-switch',
  standalone: true,
  template: `
    <fieldset>
      <legend>Light or dark</legend>
      <div class="row">
        @for (option of options; track option.value) {
          <label>
            <input type="radio" name="theme" [value]="option.value" [checked]="theme.choice() === option.value"
                   (change)="theme.choose(option.value)" />
            <span>{{ option.label }}</span>
          </label>
        }
      </div>
    </fieldset>
  `,
  styles: [`
    fieldset { border: 0; margin: 0; padding: 6px 12px 8px; min-width: 0; }
    legend { padding: 0 0 6px; color: var(--dim); font-size: 13px; }
    .row { display: flex; border: 1px solid var(--line); border-radius: 6px; }
    label { position: relative; flex: 1; text-align: center; cursor: pointer; }
    input { position: absolute; inset: 0; margin: 0; opacity: 0; cursor: pointer; }
    span { display: block; padding: 5px 0; border-radius: 5px; font-size: 14px; color: var(--dim); }
    input:checked + span { background: var(--line); color: var(--ink); font-weight: 600; }
    input:focus-visible + span { outline: 2px solid var(--run); outline-offset: 1px; }
  `],
})
export class ThemeSwitchComponent {
  protected readonly theme = inject(ThemeService);
  protected readonly options: readonly { value: ThemeChoice; label: string }[] = [
    { value: 'system', label: 'System' },
    { value: 'light', label: 'Light' },
    { value: 'dark', label: 'Dark' },
  ];
}
