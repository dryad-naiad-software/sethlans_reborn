// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, OnInit, inject } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatSnackBar } from '@angular/material/snack-bar';
import { isForbidden, refusalText } from '../../core/services/refusal-text.util';
import { UserAdminService } from '../../core/services/user-admin.service';

/** Shown while a new account needs no approval (UR-WEB-5). */
export const NO_APPROVAL_WARNING =
  'With approval off, anyone who signs up can send scenes. Scenes from people you do not know are '
  + "checked, not sandboxed, and run as the render machines' own account.";

/** The three account settings (UR-MG-6): sign-up on or off, approval, and the scene limit per user. */
@Component({
  selector: 'app-account-settings',
  standalone: true,
  imports: [
    ReactiveFormsModule, MatButtonModule, MatCardModule, MatFormFieldModule, MatInputModule, MatSlideToggleModule,
  ],
  template: `
    <mat-card class="settings-card">
      <mat-card-header>
        <mat-card-title>Sign-up settings</mat-card-title>
      </mat-card-header>
      <mat-card-content>
        <form [formGroup]="form" (ngSubmit)="save()" class="settings-form">
          <mat-slide-toggle formControlName="signup_enabled" class="signup-toggle">
            People can create an account on the sign-in page
          </mat-slide-toggle>
          <mat-slide-toggle formControlName="signup_needs_approval" class="approval-toggle">
            A new account waits for an administrator to approve it
          </mat-slide-toggle>
          @if (!form.controls.signup_needs_approval.value) {
            <p class="warning approval-warning" role="alert">{{ warning }}</p>
          }
          <mat-form-field class="limit-field" subscriptSizing="dynamic">
            <mat-label>Scene limit per user (GB)</mat-label>
            <input matInput type="number" min="1" formControlName="user_scene_limit_gb" />
            <mat-hint>Leave blank for no limit. Administrators are exempt.</mat-hint>
          </mat-form-field>
          @if (message) {
            <p class="error settings-error">{{ message }}</p>
          }
          <div>
            <button mat-raised-button color="primary" type="submit" class="save-btn"
                    [disabled]="form.invalid || saving">Save settings</button>
          </div>
        </form>
      </mat-card-content>
    </mat-card>
  `,
  styles: [`
    .settings-card { margin-bottom: 24px; max-width: 640px; }
    .settings-form { display: flex; flex-direction: column; gap: 12px; padding-top: 16px; }
    .warning { color: var(--hold); margin: 0; }
    .error { color: var(--bad); margin: 0; }
    .limit-field { max-width: 280px; }
  `],
})
export class AccountSettingsComponent implements OnInit {
  private readonly users = inject(UserAdminService);
  private readonly snackBar = inject(MatSnackBar);

  readonly warning = NO_APPROVAL_WARNING;
  readonly form = inject(FormBuilder).group({
    signup_enabled: [false],
    signup_needs_approval: [true],
    user_scene_limit_gb: [null as number | null, [Validators.min(1), Validators.max(1_000_000)]],
  });
  message = '';
  saving = false;

  ngOnInit(): void {
    this.users.settings().subscribe({
      next: settings => this.form.setValue(settings),
      error: err => { this.message = isForbidden(err) ? '' : refusalText(err, 'The settings could not be loaded.'); },
    });
  }

  save(): void {
    if (this.form.invalid || this.saving) {
      return;
    }
    this.saving = true;
    this.message = '';
    const { signup_enabled, signup_needs_approval, user_scene_limit_gb } = this.form.getRawValue();
    this.users.saveSettings({
      signup_enabled: !!signup_enabled,
      signup_needs_approval: !!signup_needs_approval,
      // A blank number field is null: no limit.
      user_scene_limit_gb: user_scene_limit_gb ?? null,
    }).subscribe({
      next: settings => {
        this.saving = false;
        this.form.setValue(settings);
        this.snackBar.open('Settings saved.', 'Dismiss', { duration: 3000 });
      },
      error: err => {
        this.saving = false;
        this.message = isForbidden(err) ? '' : refusalText(err, 'The settings could not be saved.');
      },
    });
  }
}
