// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, DestroyRef, ElementRef, OnDestroy, OnInit, computed, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { refusalText } from '../../core/services/refusal-text.util';
import { KnownComputer, SecondStepService, SecondStepState } from '../../core/services/second-step.service';
import { focusKeeper } from '../../shared/keep-focus.util';
import { dayAndYear } from '../../shared/time-text.util';
import { KnownComputersComponent } from './known-computers.component';
import { PhoneCodeDialogComponent } from './phone-code-dialog.component';
import { PhoneCodeTask, paperCodesLeft } from './phone-code-text.util';

/** The own phone code on the Account page: off or on, what can be done with it, and the computers that do not ask for it. */
@Component({
  selector: 'app-phone-code',
  standalone: true,
  // MatDialog and MatSnackBar come from the root injector, as in ConnectedComputersComponent.
  imports: [MatButtonModule, KnownComputersComponent],
  template: `
    <h2 #heading tabindex="-1">Phone code</h2>
    @if (state(); as state) {
      <div class="panel padded">
        @if (state.on) {
          <p class="state">
            <span class="is-on">On</span> since {{ since() }}. <span class="left" [class.few]="left().few">{{ left().text }}</span>
          </p>
          <div class="buttons">
            <button mat-stroked-button type="button" class="new-phone" (click)="open('newPhone')">New phone</button>
            <button mat-stroked-button type="button" class="new-codes" (click)="open('newPaperCodes')">New paper codes</button>
            <button mat-stroked-button type="button" class="turn-off mat-warn" (click)="open('turnOff')">Turn off</button>
          </div>
        } @else {
          <p>After your password, Sethlans also asks for a code from an app on your phone. Somebody who learns your
            password cannot get in with it alone.</p>
          <p>You need an authenticator app, for example the one you already use for other sites.</p>
          <button mat-stroked-button type="button" class="set-up" (click)="open('setUp')">Set up</button>
        }
      </div>
      @if (state.computers.length > 0) {
        <h3 id="known-computers">Computers that do not ask for the code</h3>
        <app-known-computers [computers]="state.computers" [busy]="forgetting()" (forget)="forget($event)" />
      }
    } @else if (failed()) {
      <p class="failed" role="alert">The phone code setting could not be read.</p>
      <button mat-stroked-button type="button" class="try-again" (click)="load()">Try again</button>
    }
  `,
  styles: [`
    :host { display: block; }
    h2 { outline: none; }
    .panel { max-width: 680px; box-sizing: border-box; }
    .panel p { max-width: 600px; margin: 0 0 12px; }
    .is-on { color: var(--go); font-weight: 600; }
    .few { color: var(--hold); font-weight: 600; }
    .buttons { display: flex; flex-wrap: wrap; gap: 10px; }
    .failed { color: var(--bad); }
  `],
  host: { '(window:beforeunload)': 'warn($event)' },
})
export class PhoneCodeComponent implements OnInit, OnDestroy {
  private readonly service = inject(SecondStepService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  /** Buttons and rows go when they have done their work. */
  private readonly keepFocus = focusKeeper(this.heading);

  protected readonly state = signal<SecondStepState | null>(null);
  protected readonly failed = signal(false);
  protected readonly forgetting = signal(false);
  protected readonly since = computed(() => dayAndYear(this.state()?.turned_on_at));
  protected readonly left = computed(() => paperCodesLeft(this.state()?.backup_codes_left ?? 0));

  private readonly destroyed = inject(DestroyRef);
  private openDialog: MatDialogRef<PhoneCodeDialogComponent> | null = null;

  ngOnInit(): void {
    this.load();
  }

  ngOnDestroy(): void {
    this.openDialog?.close();
  }

  /** Paper codes are on the way or not saved yet: the page must not be left. */
  holdsPage(): boolean {
    return this.openDialog?.componentInstance?.locked() ?? false;
  }

  warn(event: BeforeUnloadEvent): void {
    if (this.holdsPage()) event.preventDefault();
  }

  /** What is shown stays until the answer is there. */
  load(): void {
    this.service.state().pipe(takeUntilDestroyed(this.destroyed)).subscribe({
      next: state => this.show(state),
      error: () => {
        // An old state would be wrong after a change, so it goes too.
        this.show(null);
        this.failed.set(true);
      },
    });
  }

  protected open(task: PhoneCodeTask): void {
    const ref = this.dialog.open<PhoneCodeDialogComponent, PhoneCodeTask>(PhoneCodeDialogComponent, {
      data: task, width: '480px', panelClass: 'phone-code-dialog',
      // "Back" must not close it over unsaved paper codes; leaving the page closes it (ngOnDestroy).
      closeOnNavigation: false,
    });
    this.openDialog = ref;
    // At the start of closing: a sign-out closes it and then leaves the page, which must be free by then.
    ref.beforeClosed().subscribe(() => { this.openDialog = null; });
    // Also after "Cancel": a refusal may have said that something changed.
    ref.afterClosed().pipe(takeUntilDestroyed(this.destroyed)).subscribe(() => this.load());
  }

  protected forget(computer: KnownComputer): void {
    if (this.forgetting()) return;
    this.forgetting.set(true);
    this.service.forget(computer).subscribe({
      next: () => this.forgotten(computer),
      error: (err: unknown) => {
        this.forgetting.set(false);
        this.snackBar.open(refusalText(err, 'The computer could not be forgotten.'), 'Dismiss', { duration: 5000 });
        this.load();
      },
    });
  }

  private forgotten(computer: KnownComputer): void {
    this.forgetting.set(false);
    const state = this.state();
    if (state) this.show({ ...state, computers: state.computers.filter(other => other.id !== computer.id) });
  }

  private show(state: SecondStepState | null): void {
    this.keepFocus();
    this.failed.set(false);
    this.state.set(state);
  }
}
