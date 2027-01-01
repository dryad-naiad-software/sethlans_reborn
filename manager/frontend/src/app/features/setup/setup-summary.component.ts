// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, EventEmitter, Input, Output } from '@angular/core';
import { STEP_TITLES, SetupStepId } from './setup-steps';
import { SummaryLine, summaryLines } from './setup-summary';
import { PasswordConfirm, SetupForm } from './setup.types';

/** The last step: a line per step with a way back to it. */
@Component({
  selector: 'app-setup-summary',
  standalone: true,
  template: `
    @for (line of lines(); track line.step) {
      <div class="group-line line">
        <h3>{{ titles[line.step] }}</h3>
        <span class="values">{{ line.text }}</span>
        <button type="button" class="change" [attr.aria-label]="'Change: ' + titles[line.step]"
                (click)="placeChange.emit(line.step)">Change</button>
      </div>
    }
  `,
  styles: [`
    .line { padding: 12px 0; border-bottom: 1px solid var(--line); }
    h3 { flex: 0 0 140px; margin: 0; font-size: 15px; }
  `],
})
export class SetupSummaryComponent {
  @Input({ required: true }) form!: SetupForm;
  @Input({ required: true }) confirm!: PasswordConfirm;
  @Output() placeChange = new EventEmitter<SetupStepId>();

  readonly titles = STEP_TITLES;

  lines(): SummaryLine[] { return summaryLines(this.form, this.confirm); }
}
