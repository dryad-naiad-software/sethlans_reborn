// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { CardTone } from './project-card/project-card.util';

/** The thin bar of a render's progress in the colour of its state. */
@Component({
  selector: 'app-progress-bar',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<div class="fill" [style.width.%]="percent()" [style.background]="'var(--' + tone() + ')'"></div>`,
  host: {
    role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', '[attr.aria-valuenow]': 'percent()',
    '[attr.aria-label]': "'Progress of ' + name()", '[attr.aria-valuetext]': 'spoken()',
  },
  styles: [`
    :host { display: block; height: 7px; border-radius: 4px; background: var(--track); overflow: hidden; }
    .fill { height: 100%; border-radius: 4px; }
    @media (forced-colors: active) { :host { border: 1px solid; } .fill { forced-color-adjust: none; } }
  `],
})
export class ProgressBarComponent {
  readonly percent = input.required<number>();
  readonly tone = input.required<CardTone>();
  /** What it is the progress of. */
  readonly name = input.required<string>();
  /** The state in words. */
  readonly spoken = input.required<string>();
}
