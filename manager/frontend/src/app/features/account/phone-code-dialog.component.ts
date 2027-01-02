// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, DestroyRef, computed, effect, inject, signal } from '@angular/core';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { Observable } from 'rxjs';
import { PhoneSetUp, SecondStepService } from '../../core/services/second-step.service';
import { PaperCodesComponent } from './paper-codes.component';
import { PROOF_TEXT, PhoneCodeTask, StepRefusal, refusalCode, stepRefusal } from './phone-code-text.util';
import { Proof, ProofStepComponent } from './proof-step.component';
import { ScanStepComponent } from './scan-step.component';

/** Lets the style sheet fill a phone's screen with the paper codes. */
const SHOWS_CODES_CLASS = 'shows-paper-codes';

/** Everything a person does with their phone code, one step after the other. */
@Component({
  selector: 'app-phone-code-dialog',
  standalone: true,
  imports: [PaperCodesComponent, ProofStepComponent, ScanStepComponent],
  template: `
    @if (codes().length > 0) {
      <app-paper-codes [codes]="codes()" [task]="task" [(saved)]="saved" (done)="ref.close()" />
    } @else if (setUp(); as setUp) {
      <app-scan-step [title]="title" [setUp]="setUp" [busy]="busy()" [refusal]="refusal()" (typed)="confirm($event)" />
    } @else {
      <app-proof-step [task]="task" [asksCode]="asksCode()" [busy]="busy()" [refusal]="refusal()" (proved)="begin($event)" />
    }
  `,
  styles: [`:host { display: contents; }`],
})
export class PhoneCodeDialogComponent {
  protected readonly task = inject<PhoneCodeTask>(MAT_DIALOG_DATA);
  protected readonly ref = inject(MatDialogRef<PhoneCodeDialogComponent>);
  private readonly service = inject(SecondStepService);

  protected readonly title = PROOF_TEXT[this.task].title;
  protected readonly asksCode = signal(this.task !== 'setUp');
  protected readonly busy = signal(false);
  protected readonly refusal = signal<StepRefusal | null>(null);
  protected readonly setUp = signal<PhoneSetUp | null>(null);
  protected readonly codes = signal<string[]>([]);
  protected readonly saved = signal(false);

  /** Closing now would lose paper codes: they are on the way, or not saved yet. */
  readonly locked = computed(() => this.busy() || (this.codes().length > 0 && !this.saved()));

  constructor() {
    effect(() => { this.ref.disableClose = this.locked(); });
    inject(DestroyRef).onDestroy(() => {
      this.setUp.set(null);
      this.codes.set([]);
    });
  }

  protected begin({ password, code = '' }: Proof): void {
    switch (this.task) {
      case 'turnOff':
        return this.ask(this.service.turnOff(password, code), () => this.ref.close());
      case 'newPaperCodes':
        return this.ask(this.service.newPaperCodes(password, code), codes => this.show(codes));
      default:
        return this.ask(this.service.start(password, this.asksCode() ? code : undefined), setUp => this.setUp.set(setUp));
    }
  }

  protected confirm(code: string): void {
    this.ask(this.service.confirm(code), codes => this.show(codes));
  }

  private show(codes: string[]): void {
    this.setUp.set(null);
    this.ref.addPanelClass(SHOWS_CODES_CLASS);
    this.codes.set(codes);
  }

  private ask<T>(request: Observable<T>, next: (answer: T) => void): void {
    if (this.busy()) return; // the steps hear of `busy` only when the page is drawn again
    this.busy.set(true);
    this.refusal.set(null);
    request.subscribe({
      next: answer => {
        this.busy.set(false);
        next(answer);
      },
      error: (err: unknown) => {
        this.busy.set(false);
        const code = refusalCode(err);
        if (code === 'set_up_expired') this.setUp.set(null);
        // It was turned on somewhere else since the page was loaded.
        if (code === 'code_required') this.asksCode.set(true);
        this.refusal.set(stepRefusal(err));
      },
    });
  }
}
