// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, ElementRef, Injector, afterNextRender, inject, input, output, signal, viewChild } from '@angular/core';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { HttpErrorResponse } from '@angular/common/http';
import { ErrorStateMatcher } from '@angular/material/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { AuthService } from '../../core/services/auth.service';
import { refusalText } from '../../core/services/refusal-text.util';
import { clockHint } from './clock-hint.util';

/** What the manager reads as a phone code; anything else is no reason to speak of clocks. */
function isPhoneCode(typed: string): boolean {
  return /^[0-9]{6}$/.test(typed.replace(/[\s-]/g, ''));
}

/** The second step of signing in, inside the card of the sign-in page: the code from the phone, or a paper code. */
@Component({
  selector: 'app-code-step',
  standalone: true,
  imports: [
    ReactiveFormsModule, MatButtonModule, MatCardModule, MatCheckboxModule,
    MatFormFieldModule, MatInputModule, MatProgressSpinnerModule,
  ],
  template: `
    <mat-card-header>
      <mat-card-title role="heading" aria-level="1">{{ paper() ? 'Paper code' : 'Code from your phone' }}</mat-card-title>
    </mat-card-header>
    <mat-card-content>
      @if (!paper()) { <p id="code-step-help">Open the authenticator app on your phone.</p> }
      <form [formGroup]="form" (ngSubmit)="submit()">
        <mat-form-field class="full-width" subscriptSizing="dynamic">
          <mat-label>{{ paper() ? 'Paper code' : '6-digit code' }}</mat-label>
          <input matInput #field formControlName="code" class="code" [class.paper]="paper()"
                 [attr.autocomplete]="paper() ? 'off' : 'one-time-code'" [attr.inputmode]="paper() ? 'text' : 'numeric'"
                 autocapitalize="characters" spellcheck="false" [readonly]="busy()" [errorStateMatcher]="refused"
                 [aria-describedby]="paper() ? 'code-step-refusal' : 'code-step-help code-step-refusal'" />
        </mat-form-field>
        <div id="code-step-refusal" aria-live="polite">
          @if (refusal(); as text) { <p class="error">{{ text }}</p> }
          @if (hint(); as text) { <p class="hint">{{ text }}</p> }
        </div>
        <mat-checkbox formControlName="remember">Do not ask on this computer for 30 days</mat-checkbox>
        <button mat-raised-button color="primary" type="submit" class="full-width" [disabled]="busy()">
          @if (busy()) { <mat-spinner diameter="20" /> } @else { Sign in }
        </button>
      </form>
      <div class="links">
        <button type="button" class="link other-code" [disabled]="busy()" (click)="switchKind()">
          {{ paper() ? 'Use your phone instead' : 'Use a paper code instead' }}
        </button>
        <button type="button" class="link start-again" [disabled]="busy()" (click)="ended.emit('')">Start again</button>
      </div>
    </mat-card-content>
  `,
  styles: [`
    :host { display: block; }
    mat-card-header { padding-bottom: 12px; }
    mat-card-content:last-child { padding-bottom: 0; }
    p { margin: 0 0 12px; }
    .full-width { width: 100%; }
    mat-form-field { margin-bottom: 20px; }
    .code { letter-spacing: .18em; font-variant-numeric: tabular-nums; }
    .code.paper { text-transform: uppercase; }
    .error { margin: -12px 0 16px; color: var(--bad); font-size: 14px; }
    .hint { margin-bottom: 18px; color: var(--dim); font-size: 14px; }
    /* The box stands under the edge of the field; its larger touch area reaches beyond. */
    mat-checkbox { display: block; margin: -9px -11px 11px; --mat-checkbox-label-text-size: 15px; --mat-checkbox-label-text-tracking: normal; }
    .links { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0 16px; margin: 8px 0 -10px; }
    .link { padding: 10px 0; border: 0; background: none; color: var(--run); font: inherit; text-decoration: underline; cursor: pointer; }
    .link:disabled { color: var(--dim); cursor: default; }
  `],
})
export class CodeStepComponent {
  private readonly auth = inject(AuthService);
  private readonly injector = inject(Injector);
  private readonly field = viewChild.required<ElementRef<HTMLInputElement>>('field');

  /** This computer's clock minus the manager's, in seconds. */
  readonly clockDifference = input(0);
  /** The code was right; the session has started. */
  readonly signedIn = output<void>();
  /** Back to the password, with what to say about it ('' when the person asked for it). */
  readonly ended = output<string>();

  readonly paper = signal(false);
  /** One request at a time: a second one, sent before the first has answered, would end the session that one started. */
  readonly busy = signal(false);
  readonly refusal = signal('');
  readonly hint = signal('');
  readonly refused: ErrorStateMatcher = { isErrorState: () => this.refusal() !== '' };

  readonly form = inject(FormBuilder).nonNullable.group({ code: '', remember: false });

  constructor() {
    this.selectField();
  }

  switchKind(): void {
    this.paper.update(paper => !paper);
    this.form.controls.code.reset();
    this.clearRefusal();
    this.selectField();
  }

  submit(): void {
    const { code: typed, remember } = this.form.getRawValue();
    if (this.busy()) return;
    if (!typed.trim()) {
      this.selectField();
      return;
    }
    this.busy.set(true);
    this.clearRefusal();
    this.auth.secondStep(typed, remember).subscribe({
      // Stays busy: the page is left now.
      next: () => this.signedIn.emit(),
      error: (err: HttpErrorResponse) => this.showRefusal(err, typed),
    });
  }

  private showRefusal(err: HttpErrorResponse, typed: string): void {
    const text = refusalText(err, 'Signing in failed.');
    const code = err.error?.code;
    if (code === 'sign_in_expired') {
      this.ended.emit(text);
      return;
    }
    this.busy.set(false);
    this.refusal.set(text);
    this.hint.set(code === 'wrong_code' && isPhoneCode(typed) ? clockHint(this.clockDifference()) : '');
    this.selectField();
  }

  private clearRefusal(): void {
    this.refusal.set('');
    this.hint.set('');
  }

  /** The cursor into the field, with what is typed there selected, so that the next code replaces it. */
  private selectField(): void {
    afterNextRender(() => {
      const field = this.field().nativeElement;
      field.focus();
      field.select();
    }, { injector: this.injector });
  }
}
