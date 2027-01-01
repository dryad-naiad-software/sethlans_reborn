// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, inject } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { FieldErrors, fieldErrors, isForbidden, refusalText } from '../../core/services/refusal-text.util';
import { UserAdminService, UserRow } from '../../core/services/user-admin.service';

const FIELDS = ['username', 'password', 'email'];

/** Makes an account (UR-MG-2); it must change its password at its first sign-in. Closes with the new row. */
@Component({
  selector: 'app-user-create-dialog',
  standalone: true,
  imports: [ReactiveFormsModule, MatButtonModule, MatCheckboxModule, MatDialogModule, MatFormFieldModule, MatInputModule],
  template: `
    <h2 mat-dialog-title>Add a person</h2>
    <form [formGroup]="form" (ngSubmit)="submit()">
      <mat-dialog-content class="fields">
        <mat-form-field>
          <mat-label>Username</mat-label>
          <input matInput formControlName="username" autocomplete="off" />
        </mat-form-field>
        @for (text of errors['username'] ?? []; track text) {
          <p class="error username-error">{{ text }}</p>
        }
        <mat-form-field class="password-field" subscriptSizing="dynamic">
          <mat-label>Password</mat-label>
          <input matInput type="password" formControlName="password" autocomplete="new-password" />
          <mat-hint>They must change it at their first sign-in.</mat-hint>
        </mat-form-field>
        @for (text of errors['password'] ?? []; track text) {
          <p class="error password-error">{{ text }}</p>
        }
        <mat-form-field>
          <mat-label>Email (optional)</mat-label>
          <input matInput type="email" formControlName="email" autocomplete="off" />
        </mat-form-field>
        @for (text of errors['email'] ?? []; track text) {
          <p class="error email-error">{{ text }}</p>
        }
        <mat-checkbox formControlName="is_admin" class="admin-box">Admin</mat-checkbox>
        <mat-checkbox formControlName="may_send_unreal" class="unreal-box">May use Unreal</mat-checkbox>
        @if (message) {
          <p class="error form-error">{{ message }}</p>
        }
      </mat-dialog-content>
      <mat-dialog-actions align="end">
        <button mat-button type="button" mat-dialog-close>Cancel</button>
        <button mat-raised-button color="primary" type="submit" class="create-submit"
                [disabled]="form.invalid || submitting">Add</button>
      </mat-dialog-actions>
    </form>
  `,
  styles: [`
    .fields { display: flex; flex-direction: column; min-width: min(340px, 70vw); }
    .password-field { margin-bottom: 12px; }
    .error { color: var(--bad); font-size: 14px; margin: 0 0 12px; }
  `],
})
export class UserCreateDialogComponent {
  private readonly ref = inject(MatDialogRef<UserCreateDialogComponent, UserRow>);
  private readonly users = inject(UserAdminService);

  readonly form = inject(FormBuilder).nonNullable.group({
    username: ['', Validators.required],
    password: ['', Validators.required],
    email: [''],
    is_admin: [false],
    may_send_unreal: [false],
  });
  errors: FieldErrors = {};
  message = '';
  submitting = false;

  submit(): void {
    if (this.form.invalid || this.submitting) {
      return;
    }
    this.submitting = true;
    this.errors = {};
    this.message = '';
    const { email, ...rest } = this.form.getRawValue();
    this.users.create(email.trim() ? { ...rest, email: email.trim() } : rest).subscribe({
      next: row => this.ref.close(row),
      // The typed input stays in the form; only the messages change.
      error: err => {
        this.submitting = false;
        this.errors = Object.fromEntries(Object.entries(fieldErrors(err)).filter(([key]) => FIELDS.includes(key)));
        if (Object.keys(this.errors).length === 0) {
          this.message = isForbidden(err) ? '' : refusalText(err, 'The account could not be created.');
        }
      },
    });
  }
}
