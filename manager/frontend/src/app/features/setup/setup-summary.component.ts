// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, EventEmitter, Input, Output } from '@angular/core';
import { STEP_TITLES, SetupPlace } from './setup-steps';
import { SummaryLine, summaryLines, unusualSettings } from './setup-summary';
import { PasswordConfirm, SetupForm, SetupProposed } from './setup.types';

/** The last step: a line per step with a way back to it, and what only the advanced mode can change. */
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
    <div class="group-line line">
      <h3>Files</h3>
      <span class="values">{{ form.data_folder.path }}</span>
      <button type="button" class="change" aria-label="Change: Files, in advanced mode"
              (click)="placeChange.emit('advanced')">Change</button>
    </div>
    @if (unusual().length) {
      <div class="group-line line unusual">
        <h3>Also set</h3>
        <span class="values">
          @for (text of unusual(); track text) { <span class="setting">{{ text }}</span> }
          <span class="setting">These can be changed in advanced mode only.</span>
        </span>
        <button type="button" class="change" aria-label="Change: Also set, in advanced mode"
                (click)="placeChange.emit('advanced')">Change</button>
      </div>
    }
    <p class="hint">Nothing has been saved yet. Finish setup checks everything and starts Sethlans.</p>
  `,
  styles: [`
    .line { padding: 12px 0; border-bottom: 1px solid var(--line); }
    h3 { flex: 0 0 140px; margin: 0; font-size: 15px; }
    .setting { display: block; }
    .hint { margin: 16px 0 0; }
  `],
})
export class SetupSummaryComponent {
  @Input({ required: true }) form!: SetupForm;
  @Input({ required: true }) confirm!: PasswordConfirm;
  @Input({ required: true }) proposed!: SetupProposed;
  @Output() placeChange = new EventEmitter<SetupPlace>();

  readonly titles = STEP_TITLES;

  lines(): SummaryLine[] { return summaryLines(this.form, this.confirm); }
  unusual(): string[] { return unusualSettings(this.form, this.proposed); }
}
