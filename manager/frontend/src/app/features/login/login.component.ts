// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, ElementRef, Injector, OnInit, afterNextRender, inject, viewChild } from '@angular/core';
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
import { AuthService, SignInRefusal } from '../../core/services/auth.service';
import {
  RETURN_URL_PARAM,
  returnUrlTree,
} from '../../core/services/login-redirect.util';
import { CodeStepComponent } from './code-step.component';

@Component({
  selector: 'app-login',
  standalone: true,
  imports: [
    AppLogoComponent,
    CodeStepComponent,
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
        @if (askForCode) {
          <app-code-step [clockDifference]="clockDifference" (signedIn)="leave()" (ended)="backToPassword($event)" />
        } @else {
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
                <input matInput #password type="password" formControlName="password" />
              </mat-form-field>
              @if (errorMessage) {
                <p class="error-message" role="alert">{{ errorMessage }}</p>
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
        }
      </mat-card>
    </div>
  `,
  styles: [`
    .login-container {
      display: flex;
      justify-content: center;
      align-items: center;
      min-height: 80vh;
      padding: 0 16px;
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
  private readonly injector = inject(Injector);
  private readonly passwordField = viewChild<ElementRef<HTMLInputElement>>('password');

  form: FormGroup = this.fb.group({
    username: ['', Validators.required],
    password: ['', Validators.required],
  });

  errorMessage = '';
  submitting = false;
  /** Sign-up is on (UR-WEB-3): shows the "Create an account" link. */
  signupEnabled = false;
  /** The password was right and the account has the phone code on. */
  askForCode = false;
  /** This computer's clock minus the manager's, in seconds. */
  clockDifference = 0;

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
      next: () => this.leave(),
      error: (err: HttpErrorResponse) => {
        this.submitting = false;
        const refusal = err.error as SignInRefusal | null;
        if (refusal?.code === 'second_step_required') {
          this.startCodeStep(refusal);
          return;
        }
        this.errorMessage =
          err.error?.detail || err.error?.message || 'Signing in failed.';
      },
    });
  }

  /** Back to the page the user asked for before signing in (#450). */
  leave(): void {
    this.router.navigateByUrl(returnUrlTree(
      this.router,
      this.route.snapshot.queryParamMap.get(RETURN_URL_PARAM),
    ));
  }

  /** The password has to be typed again; the username stays. */
  backToPassword(message: string): void {
    this.askForCode = false;
    this.errorMessage = message;
    afterNextRender(() => this.passwordField()?.nativeElement.focus(), { injector: this.injector });
  }

  private startCodeStep(refusal: SignInRefusal): void {
    this.form.controls['password'].reset('');
    this.clockDifference = refusal.manager_time === undefined ? 0 : Date.now() / 1000 - refusal.manager_time;
    this.askForCode = true;
  }
}
