// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, Input } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { Choice, ChoiceCardsComponent } from '../../../shared/choice-cards.component';
import { SetupFieldErrorsComponent } from '../setup-field-errors.component';
import { errorsFor } from '../setup-errors';
import { MODES } from '../setup-summary';
import { FieldErrors, SetupForm, SetupMode } from '../setup.types';

const ORDER: SetupMode[] = ['manager_worker', 'manager', 'worker'];

/** What this computer shall do, of what the server offers, and whether Sethlans starts by itself. */
@Component({
  selector: 'app-setup-mode-section',
  standalone: true,
  imports: [FormsModule, MatCheckboxModule, ChoiceCardsComponent, SetupFieldErrorsComponent],
  template: `
    <app-choice-cards legend="What shall this computer do?" [choices]="choices()" [value]="form.mode"
                      (chosen)="form.mode = $event" />
    <app-setup-field-errors [messages]="err('mode')" />
    <mat-checkbox class="setup-block start-at-login" [(ngModel)]="form.launcher.start_at_login">
      Start Sethlans when I log in
    </mat-checkbox>
    <app-setup-field-errors [messages]="err('launcher').concat(err('launcher.start_at_login'))" />
    <p class="setup-note">This computer: {{ form.hostname }}
      {{ form.addresses.length ? '(' + form.addresses.join(', ') + ')' : '' }}</p>
  `,
})
export class SetupModeSectionComponent {
  @Input({ required: true }) form!: SetupForm;
  @Input() errors: FieldErrors = {};

  err(key: string): string[] {
    return errorsFor(this.errors, key);
  }

  choices(): Choice<SetupMode>[] {
    return ORDER.filter(mode => this.form.modes.includes(mode)).map(mode => ({ value: mode, ...MODES[mode] }));
  }
}
