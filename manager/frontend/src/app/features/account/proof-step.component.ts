// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, ElementRef, computed, inject, input, output, viewChild } from '@angular/core';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { ErrorStateMatcher } from '@angular/material/core';
import { MatDialogModule } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { PROOF_TEXT, PhoneCodeTask, StepRefusal } from './phone-code-text.util';
import { selectField, selectRefused } from './step-field.util';

/** What a person typed to prove who they are; `code` only when it was asked for. */
export interface Proof {
  password: string;
  code?: string;
}

/** The first step of every phone code dialog: the password, and a code while the phone code is on. */
@Component({
  selector: 'app-proof-step',
  standalone: true,
  imports: [ReactiveFormsModule, MatButtonModule, MatDialogModule, MatFormFieldModule, MatInputModule],
  template: `
    <form [formGroup]="form" (ngSubmit)="submit()">
      <h2 mat-dialog-title>{{ text().title }}</h2>
      <mat-dialog-content>
        @if (steps()) { <p class="step">Step 1 of 3</p> }
        <p>{{ text().text }}</p>
        <mat-form-field subscriptSizing="dynamic">
          <mat-label>Password</mat-label>
          <input matInput #password type="password" formControlName="password" autocomplete="current-password"
                 [readonly]="busy()" [errorStateMatcher]="wrongPassword" aria-describedby="proof-refusal" />
        </mat-form-field>
        @if (asksCode()) {
          <mat-form-field subscriptSizing="dynamic">
            <mat-label>Code from your phone, or a paper code</mat-label>
            <input matInput #code class="code" formControlName="code" autocomplete="one-time-code" autocapitalize="characters"
                   spellcheck="false" [readonly]="busy()" [errorStateMatcher]="wrongCode" aria-describedby="proof-refusal" />
          </mat-form-field>
        }
        <div id="proof-refusal" aria-live="polite">
          @if (refusal(); as refusal) { <p class="error">{{ refusal.text }}</p> }
        </div>
      </mat-dialog-content>
      <mat-dialog-actions align="end">
        <button mat-button type="button" mat-dialog-close [disabled]="busy()">Cancel</button>
        <button mat-raised-button type="submit" class="go" disabledInteractive
                [color]="task() === 'turnOff' ? 'warn' : 'primary'" [disabled]="busy()">{{ text().button }}</button>
      </mat-dialog-actions>
    </form>
  `,
  styles: [`:host, form { display: contents; }`],
})
export class ProofStepComponent {
  readonly task = input.required<PhoneCodeTask>();
  readonly asksCode = input.required<boolean>();
  readonly busy = input.required<boolean>();
  readonly refusal = input.required<StepRefusal | null>();
  readonly proved = output<Proof>();

  protected readonly text = computed(() => PROOF_TEXT[this.task()]);
  protected readonly steps = computed(() => this.task() === 'setUp' || this.task() === 'newPhone');
  protected readonly form = inject(FormBuilder).nonNullable.group({ password: '', code: '' });
  protected readonly wrongPassword: ErrorStateMatcher = { isErrorState: () => this.refusal()?.field === 'password' };
  protected readonly wrongCode: ErrorStateMatcher = { isErrorState: () => this.refusal()?.field === 'code' };

  private readonly passwordField = viewChild.required<ElementRef<HTMLInputElement>>('password');
  private readonly codeField = viewChild<ElementRef<HTMLInputElement>>('code');

  constructor() {
    selectRefused(this.refusal, refusal => (refusal.field === 'code' ? this.codeField() : this.passwordField())?.nativeElement);
  }

  protected submit(): void {
    if (this.busy()) return;
    const { password, code } = this.form.getRawValue();
    if (!password) selectField(this.passwordField().nativeElement);
    else if (this.asksCode() && !code.trim()) selectField(this.codeField()?.nativeElement);
    else this.proved.emit(this.asksCode() ? { password, code } : { password });
  }
}
