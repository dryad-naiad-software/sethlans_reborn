// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, Input } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { SetupFieldErrorsComponent } from '../setup-field-errors.component';
import { errorsFor } from '../setup-errors';
import { maySharePassword, sharesPassword } from '../setup-steps';
import { FieldErrors, PasswordConfirm, SetupForm } from '../setup.types';

/** The password of this computer's own page: that of the admin account beside it, or its own. */
@Component({
  selector: 'app-setup-page-password',
  standalone: true,
  imports: [FormsModule, MatCheckboxModule, MatFormFieldModule, MatInputModule, SetupFieldErrorsComponent],
  template: `
    @let worker = form.worker;
    <p class="setup-note">
      A computer that renders has a small page of its own, where its work can be seen and stopped.
      The page asks for a password.
    </p>
    @if (mayShare()) {
      <mat-checkbox class="setup-block same-password" [(ngModel)]="confirm.same">
        Use the same password for this computer's page
      </mat-checkbox>
    }
    @if (!shares()) {
      <mat-form-field class="full-width">
        <mat-label>Page password</mat-label>
        <input matInput type="password" [(ngModel)]="worker.ui_password" autocomplete="new-password"
               [placeholder]="worker.ui_password_set ? 'Empty: keep the current password' : ''" />
      </mat-form-field>
    }
    <app-setup-field-errors [messages]="messages()" />
    @if (!shares()) {
      <mat-form-field class="full-width">
        <mat-label>Page password again</mat-label>
        <input matInput type="password" [(ngModel)]="confirm.worker" autocomplete="new-password" />
      </mat-form-field>
      @if (confirm.worker && confirm.worker !== worker.ui_password) {
        <div class="setup-error" role="alert">The passwords are not the same.</div>
      }
    }
  `,
})
export class SetupPagePasswordComponent {
  @Input({ required: true }) form!: SetupForm;
  @Input() errors: FieldErrors = {};
  @Input({ required: true }) confirm!: PasswordConfirm;

  messages(): string[] {
    return errorsFor(this.errors, 'worker.ui_password');
  }

  mayShare(): boolean {
    return maySharePassword(this.form);
  }

  shares(): boolean {
    return sharesPassword(this.form, this.confirm);
  }
}
