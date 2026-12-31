// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, OnInit, inject } from '@angular/core';
import {
  ReactiveFormsModule,
  FormBuilder,
  FormGroup,
  Validators,
} from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { HttpErrorResponse } from '@angular/common/http';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { AppLogoComponent } from '../../shared/app-logo.component';
import { AuthService } from '../../core/services/auth.service';
import {
  RETURN_URL_PARAM,
  returnUrlTree,
} from '../../core/services/login-redirect.util';

@Component({
  selector: 'app-login',
  standalone: true,
  imports: [
    AppLogoComponent,
    ReactiveFormsModule,
    RouterLink,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatButtonModule,
    MatProgressSpinnerModule,
  ],
  template: `
    <div class="login-container">
      <mat-card class="login-card">
        <app-logo />
        <mat-card-header>
          <mat-card-title>Sign in</mat-card-title>
        </mat-card-header>
        <mat-card-content>
          <form [formGroup]="form" (ngSubmit)="onLogin()">
            <mat-form-field class="full-width">
              <mat-label>Username</mat-label>
              <input matInput formControlName="username" />
            </mat-form-field>
            <mat-form-field class="full-width">
              <mat-label>Password</mat-label>
              <input matInput type="password" formControlName="password" />
            </mat-form-field>
            @if (errorMessage) {
              <p class="error-message">{{ errorMessage }}</p>
            }
            <button
              mat-raised-button
              color="primary"
              type="submit"
              class="full-width"
              [disabled]="form.invalid || submitting"
            >
              @if (submitting) {
                <mat-spinner diameter="20" />
              } @else {
                Sign in
              }
            </button>
          </form>
          @if (signupEnabled) {
            <p class="signup-row">
              <a routerLink="/signup" class="signup-link">Create an account</a>
            </p>
          }
        </mat-card-content>
      </mat-card>
    </div>
  `,
  styles: [`
    .login-container {
      display: flex;
      justify-content: center;
      align-items: center;
      min-height: 80vh;
    }
    .login-card {
      width: 400px;
      max-width: 100%;
      box-sizing: border-box;
      padding: 24px;
    }
    app-logo { margin: 0 16px 12px; }
    mat-card-header { padding-bottom: 12px; }
    .full-width { width: 100%; }
    .signup-row { margin: 16px 0 0; text-align: center; }
    .error-message {
      color: var(--bad);
      font-size: 14px;
      margin: 0 0 16px;
    }
  `],
})
export class LoginComponent implements OnInit {
  private readonly fb = inject(FormBuilder);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly authService = inject(AuthService);

  form: FormGroup = this.fb.group({
    username: ['', Validators.required],
    password: ['', Validators.required],
  });

  errorMessage = '';
  submitting = false;
  /** Sign-up is on (UR-WEB-3): shows the "Create an account" link. */
  signupEnabled = false;

  ngOnInit(): void {
    this.authService.signUpState().subscribe({
      next: state => { this.signupEnabled = state.enabled; },
      error: () => { this.signupEnabled = false; },
    });
  }

  onLogin(): void {
    if (this.form.invalid || this.submitting) {
      return;
    }
    this.submitting = true;
    this.errorMessage = '';
    const { username, password } = this.form.value;
    this.authService.login(username, password).subscribe({
      // Back to the page the user asked for before signing in (#450).
      next: () => this.router.navigateByUrl(returnUrlTree(
        this.router,
        this.route.snapshot.queryParamMap.get(RETURN_URL_PARAM),
      )),
      error: (err: HttpErrorResponse) => {
        this.submitting = false;
        this.errorMessage =
          err.error?.detail || err.error?.message || 'Signing in failed.';
      },
    });
  }
}
