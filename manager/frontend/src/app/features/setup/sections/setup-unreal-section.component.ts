// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, Input } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { SetupFieldErrorsComponent } from '../setup-field-errors.component';
import { errorsFor } from '../setup-errors';
import { FieldErrors, SetupForm } from '../setup.types';

/** Whether this computer takes Unreal Engine work. */
@Component({
  selector: 'app-setup-unreal-section',
  standalone: true,
  imports: [FormsModule, MatSlideToggleModule, SetupFieldErrorsComponent],
  template: `
    <ul class="setup-switches">
      <li>
        <mat-slide-toggle class="unreal" labelPosition="before" [(ngModel)]="form.worker.unreal_enabled"
                          [disabled]="form.worker.unreal_enabled_env">
          <strong>Unreal Engine work</strong>
          <span>only when Unreal Engine is installed on this computer</span>
        </mat-slide-toggle>
      </li>
    </ul>
    @if (form.worker.unreal_enabled_env) {
      <p class="setup-note">An environment variable sets this; it is not changed here.</p>
    }
    <app-setup-field-errors [messages]="messages()" />
  `,
})
export class SetupUnrealSectionComponent {
  @Input({ required: true }) form!: SetupForm;
  @Input() errors: FieldErrors = {};

  messages(): string[] {
    return errorsFor(this.errors, 'worker.unreal_enabled');
  }
}
