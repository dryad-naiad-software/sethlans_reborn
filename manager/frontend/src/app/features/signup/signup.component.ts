// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, OnInit, inject } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { WAITING_FOR_APPROVAL_TEXT } from '../../core/services/approval-text';
import { AppLogoComponent } from '../../shared/app-logo.component';
import { AuthService } from '../../core/services/auth.service';
import { FieldErrors, fieldErrors, refusalText } from '../../core/services/refusal-text.util';

const FIELDS = ['username', 'password', 'email'];

/** "Create an account" (UR-WEB-3): username, password, optional email. It never signs anyone in. */
@Component({
  selector: 'app-signup',
  standalone: true,
  imports: [
    ReactiveFormsModule, RouterLink, MatButtonModule, MatCardModule,
    MatFormFieldModule, MatInputModule, MatProgressSpinnerModule, AppLogoComponent,
  ],
  template: `
    <div class="signup-container">
      <mat-card class="signup-card">
        <app-logo />
        <mat-card-header>
          <mat-card-title>Create an account</mat-card-title>
        </mat-card-header>
        <mat-card-content>
          @switch (state) {
            @case ('off') {
              <p class="result off-text">{{ offText }}</p>
              <a mat-button routerLink="/login" class="login-link">Back to sign in</a>
            }
            @case ('pending') {
              <p class="result pending-text">{{ pendingText }} You can sign in once it is approved.</p>
              <a mat-button routerLink="/login" class="login-link">Back to sign in</a>
            }
            @case ('active') {
              <p class="result active-text">Your account is ready. You can sign in now.</p>
              <a mat-raised-button color="primary" routerLink="/login" class="login-link">Sign in</a>
            }
            @default {
              <form [formGroup]="form" (ngSubmit)="submit()">
                <mat-form-field class="full-width hinted" subscriptSizing="dynamic">
                  <mat-label>Username</mat-label>
                  <input matInput formControlName="username" autocomplete="username" />
                  @if (!errors['username']) { <mat-hint>3 to 32 letters, digits, dots, dashes or underscores</mat-hint> }
                </mat-form-field>
                @for (text of errors['username'] ?? []; track text) {
                  <p class="error username-error">{{ text }}</p>
                }
                <mat-form-field class="full-width hinted" subscriptSizing="dynamic">
                  <mat-label>Password</mat-label>
                  <input matInput type="password" formControlName="password" autocomplete="new-password" />
                  @if (!errors['password']) { <mat-hint>At least 8 characters, not only digits, and not a common password</mat-hint> }
                </mat-form-field>
                @for (text of errors['password'] ?? []; track text) {
                  <p class="error password-error">{{ text }}</p>
                }
                <mat-form-field class="full-width">
                  <mat-label>Email (optional)</mat-label>
                  <input matInput type="email" formControlName="email" autocomplete="email" />
                </mat-form-field>
                @for (text of errors['email'] ?? []; track text) {
                  <p class="error email-error">{{ text }}</p>
                }
                @if (message) {
                  <p class="error form-error">{{ message }}</p>
                }
                <button mat-raised-button color="primary" type="submit" class="full-width submit-btn"
                        [disabled]="form.invalid || submitting">
                  @if (submitting) {
                    <mat-spinner diameter="20" />
                  } @else {
                    Create account
                  }
                </button>
                <a mat-button routerLink="/login" class="login-link">Back to sign in</a>
              </form>
            }
          }
        </mat-card-content>
      </mat-card>
    </div>
  `,
  styles: [`
    .signup-container { display: flex; justify-content: center; align-items: center; min-height: 80vh; }
    .signup-card { width: 400px; max-width: 100%; box-sizing: border-box; padding: 24px; }
    app-logo { margin: 0 16px 12px; }
    mat-card-header { padding-bottom: 12px; }
    .full-width { width: 100%; }
    .hinted { margin-bottom: 12px; }
    .error { color: var(--bad); font-size: 14px; margin: 0 0 12px; }
    .login-link { margin-top: 8px; }
  `],
})
export class SignupComponent implements OnInit {
  private readonly fb = inject(FormBuilder);
  private readonly auth = inject(AuthService);

  readonly pendingText = WAITING_FOR_APPROVAL_TEXT;
  readonly offText = 'Sign-up is not available.';
  readonly form = this.fb.nonNullable.group({
    username: ['', Validators.required],
    password: ['', Validators.required],
    email: [''],
  });

  /** `'off'` while sign-up is off; `'pending'` or `'active'` after the 201; empty while the form shows. */
  state = '';
  errors: FieldErrors = {};
  message = '';
  submitting = false;

  ngOnInit(): void {
    this.auth.signUpState().subscribe({
      next: open => { if (!open.enabled) { this.state = 'off'; } },
      // The form stays; the server refuses a sign-up that is off.
      error: () => undefined,
    });
  }

  submit(): void {
    if (this.form.invalid || this.submitting) {
      return;
    }
    this.submitting = true;
    this.errors = {};
    this.message = '';
    const { username, password, email } = this.form.getRawValue();
    this.auth.signUp(email.trim() ? { username, password, email: email.trim() } : { username, password }).subscribe({
      next: result => {
        this.submitting = false;
        this.state = result.state === 'active' ? 'active' : 'pending';
      },
      // The typed input stays in the form; only the messages change.
      error: err => {
        this.submitting = false;
        const all = fieldErrors(err);
        this.errors = Object.fromEntries(Object.entries(all).filter(([key]) => FIELDS.includes(key)));
        if (Object.keys(this.errors).length === 0) {
          this.message = refusalText(err, 'Signing up failed. Try again later.');
        }
      },
    });
  }
}
