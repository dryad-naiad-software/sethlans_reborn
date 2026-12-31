// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject, output } from '@angular/core';
import { AbstractControl, FormBuilder, ReactiveFormsModule, ValidationErrors, Validators } from '@angular/forms';
import { HttpErrorResponse } from '@angular/common/http';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { AuthService, PasswordError } from '../../core/services/auth.service';

/** The new password and its confirmation must match. */
export function passwordsMatch(group: AbstractControl): ValidationErrors | null {
  return group.get('new_password')?.value === group.get('confirm')?.value ? null : { mismatch: true };
}

/** Change the own password (UR-WEB-4): current + new + confirm; shows the 400 field errors and the `detail` of 409/429. */
@Component({
  selector: 'app-password-form',
  standalone: true,
  imports: [ReactiveFormsModule, MatButtonModule, MatFormFieldModule, MatInputModule],
  template: `
    <form [formGroup]="form" (ngSubmit)="submit()" class="password-form">
      <mat-form-field>
        <mat-label>Current password</mat-label>
        <input matInput type="password" formControlName="current_password" autocomplete="current-password" />
      </mat-form-field>
      @for (message of fieldErrors.current_password ?? []; track message) {
        <p class="error current-error">{{ message }}</p>
      }
      <mat-form-field>
        <mat-label>New password</mat-label>
        <input matInput type="password" formControlName="new_password" autocomplete="new-password" />
      </mat-form-field>
      @for (message of fieldErrors.new_password ?? []; track message) {
        <p class="error new-error">{{ message }}</p>
      }
      <mat-form-field>
        <mat-label>Confirm new password</mat-label>
        <input matInput type="password" formControlName="confirm" autocomplete="new-password" />
      </mat-form-field>
      @if (form.hasError('mismatch') && form.controls['confirm'].dirty) {
        <p class="error mismatch-error">The two new passwords differ.</p>
      }
      @if (detail) {
        <p class="error detail-error">{{ detail }}</p>
      }
      <button mat-raised-button color="primary" type="submit" class="change-btn" [disabled]="form.invalid || submitting">
        Change password
      </button>
    </form>
  `,
  styles: [`
    .password-form { display: flex; flex-direction: column; max-width: 360px; }
    .error { color: var(--bad); font-size: 14px; margin: 0 0 12px; }
  `],
})
export class PasswordFormComponent {
  private readonly auth = inject(AuthService);
  private readonly fb = inject(FormBuilder);

  /** Fired after the 204. */
  readonly changed = output<void>();

  readonly form = this.fb.group({
    current_password: ['', Validators.required],
    new_password: ['', Validators.required],
    confirm: ['', Validators.required],
  }, { validators: passwordsMatch });

  fieldErrors: PasswordError = {};
  detail = '';
  submitting = false;

  submit(): void {
    if (this.form.invalid || this.submitting) {
      return;
    }
    this.submitting = true;
    this.fieldErrors = {};
    this.detail = '';
    const { current_password, new_password } = this.form.getRawValue();
    this.auth.changePassword(current_password ?? '', new_password ?? '').subscribe({
      next: () => {
        this.submitting = false;
        this.form.reset();
        this.changed.emit();
      },
      // The typed input stays in the form; only the messages change.
      error: (err: HttpErrorResponse) => {
        this.submitting = false;
        this.showError(err);
      },
    });
  }

  private showError(err: HttpErrorResponse): void {
    const body = (err.error ?? {}) as PasswordError;
    if (err.status === 400 && (body.current_password || body.new_password)) {
      this.fieldErrors = { current_password: body.current_password, new_password: body.new_password };
    }
    if (!this.fieldErrors.current_password && !this.fieldErrors.new_password) {
      this.detail = typeof body.detail === 'string' && body.detail
        ? body.detail
        : 'The password could not be changed.';
    }
  }
}
