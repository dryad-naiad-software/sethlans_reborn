// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { isForbidden, refusalText } from '../../core/services/refusal-text.util';
import { UserAdminService, UserRow } from '../../core/services/user-admin.service';

/** Sets a new password for an account (UR-MG-3); it must change it at its next sign-in. Closes with the row. */
@Component({
  selector: 'app-reset-password-dialog',
  standalone: true,
  imports: [ReactiveFormsModule, MatButtonModule, MatDialogModule, MatFormFieldModule, MatInputModule],
  template: `
    <h2 mat-dialog-title>Reset password of {{ user.username }}</h2>
    <form [formGroup]="form" (ngSubmit)="submit()">
      <mat-dialog-content>
        <p>Their connected computers are disconnected, and they choose a new password at the next sign-in.</p>
        <mat-form-field class="full-width">
          <mat-label>New password</mat-label>
          <input matInput type="password" formControlName="password" autocomplete="new-password" />
        </mat-form-field>
        @if (message) {
          <p class="error">{{ message }}</p>
        }
      </mat-dialog-content>
      <mat-dialog-actions align="end">
        <button mat-button type="button" mat-dialog-close>Cancel</button>
        <button mat-raised-button color="primary" type="submit" class="reset-submit"
                [disabled]="form.invalid || submitting">Reset password</button>
      </mat-dialog-actions>
    </form>
  `,
  styles: [`
    .full-width { width: 100%; }
    .error { color: var(--bad); font-size: 14px; }
  `],
})
export class ResetPasswordDialogComponent {
  readonly user = inject<UserRow>(MAT_DIALOG_DATA);
  private readonly ref = inject(MatDialogRef<ResetPasswordDialogComponent, UserRow>);
  private readonly users = inject(UserAdminService);

  readonly form = inject(FormBuilder).nonNullable.group({ password: ['', Validators.required] });
  message = '';
  submitting = false;

  submit(): void {
    if (this.form.invalid || this.submitting) {
      return;
    }
    this.submitting = true;
    this.message = '';
    this.users.resetPassword(this.user.id, this.form.getRawValue().password).subscribe({
      next: row => this.ref.close(row),
      // The typed password stays; only the message changes.
      error: err => {
        this.submitting = false;
        this.message = isForbidden(err) ? '' : refusalText(err, 'The password could not be reset.');
      },
    });
  }
}
