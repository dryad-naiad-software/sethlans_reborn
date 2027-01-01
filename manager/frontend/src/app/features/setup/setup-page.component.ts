// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Location } from '@angular/common';
import { Component, DOCUMENT, HostListener, OnDestroy, OnInit, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { ActivatedRoute, Router } from '@angular/router';
import { Subscription, catchError, forkJoin, of } from 'rxjs';
import { AppLogoComponent } from '../../shared/app-logo.component';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { SetupApiService } from './setup-api.service';
import { SetupDraft, applyDraft, draftOf, dropDraft, readDraft, writeDraft } from './setup-draft';
import { SetupFinishComponent } from './setup-finish.component';
import { SetupFormComponent } from './setup-form.component';
import { SetupStepId, isStep } from './setup-steps';
import { SetupTokenComponent } from './setup-token.component';
import { FinishInfo, PasswordConfirm, SetupFailure, SetupForm, SetupHealth, SetupProposed } from './setup.types';

type Step = 'starting' | 'normal' | 'token' | 'loading' | 'form' | 'finish' | 'broken';

const STEP_PARAM = 'step';
/** Whether this tab was opened with the setup page: then there is nothing to go back to. */
const ALONE_KEY = 'sethlans.setup.alone';

/**
 * The setup page at /setup/, served by setup mode. It talks to the setup
 * API only (no login, no runtime endpoint): health, then the token, then
 * the form (about 5 s), then the finish page.
 *
 * The address names the step of the form (`?step=cards`), so the browser's
 * Back goes one step back. The address without a step lies before the first
 * one: whoever gets there is asked before the page is left.
 */
@Component({
  selector: 'app-setup-page',
  standalone: true,
  imports: [MatButtonModule, MatProgressSpinnerModule, AppLogoComponent,
    SetupFinishComponent, SetupFormComponent, SetupTokenComponent],
  templateUrl: './setup-page.component.html',
  styles: [`
    .setup-bar { display: flex; align-items: center; height: 58px; padding: 0 34px; background: var(--bar); color-scheme: dark; }
    main { max-width: 792px; margin: 0 auto; padding: 30px 16px 48px; box-sizing: border-box; }
    h1 { margin: 0 0 18px; text-align: center; }
    .starting { margin: 40px auto; }
    .loading { display: flex; align-items: center; gap: 14px; }
    .loading p { margin: 0; }
    @media (max-width: 599.98px) {
      .setup-bar { height: 52px; padding: 0 16px; }
      main { padding-top: 18px; }
      h1 { text-align: start; }
    }
  `],
})
export class SetupPageComponent implements OnInit, OnDestroy {
  private readonly api = inject(SetupApiService);
  private readonly document = inject(DOCUMENT);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly location = inject(Location);
  private readonly dialog = inject(MatDialog);

  step: Step = 'starting';
  notice = '';
  note = '';
  bootId = '';
  form: SetupForm | null = null;
  confirm: PasswordConfirm = { admin: '', worker: '', same: true };
  proposed: SetupProposed = { workerName: '', dataPath: '' };
  place: SetupStepId = 'computer';
  /** "More settings" in the last step is open. */
  more = false;
  finish: FinishInfo | null = null;
  /** The entries of a session that ended while the page stayed open. */
  private kept: SetupDraft | null = null;
  private subscription?: Subscription;
  private moves?: Subscription;

  ngOnInit(): void {
    this.noteHistory();
    this.moves = this.route.queryParamMap.subscribe(params => this.moved(params.get(STEP_PARAM)));
    this.subscription = this.api.health().subscribe({
      next: health => this.started(health),
      // No health answer: still try the token; its own errors say more.
      error: () => this.backToToken(''),
    });
  }

  ngOnDestroy(): void {
    this.subscription?.unsubscribe();
    this.moves?.unsubscribe();
  }

  /** A reload, or the page is left: the entries stay in this tab, without the passwords. */
  @HostListener('window:pagehide')
  keepEntries(): void {
    if (this.form) writeDraft(this.form, this.confirm, this.more, this.bootId);
  }

  loadForm(): void {
    this.step = 'loading';
    this.subscription?.unsubscribe();
    // The health answer is read again with the form: setup mode may have
    // restarted since the page loaded, and the finish page needs its boot id.
    const health = this.api.health().pipe(catchError(() => of(null)));
    this.subscription = forkJoin({ form: this.api.form(), health }).subscribe({
      next: ({ form, health: answer }) => {
        this.bootId = answer?.boot_id ?? this.bootId;
        this.show(form);
      },
      error: (failure: SetupFailure) => {
        if (failure.status === 403) {
          this.api.clearSession();
          this.backToToken('The setup session ended; enter the setup token again.');
          return;
        }
        this.notice = `The form could not be read: ${failure.message}`;
        this.step = 'broken';
      },
    });
  }

  go(place: SetupStepId, replaceUrl = false): void {
    void this.router.navigate([], { relativeTo: this.route, queryParams: { [STEP_PARAM]: place }, replaceUrl });
  }

  finished(info: FinishInfo): void {
    this.finish = info;
    this.form = null;
    this.step = 'finish';
    dropDraft();
    void this.router.navigate([], { relativeTo: this.route, queryParams: {}, replaceUrl: true });
  }

  /** The session ended: the entries stay in memory, passwords too, until the token was entered again. */
  lost(notice: string): void {
    if (this.form) this.kept = draftOf(this.form, this.confirm, this.more, this.bootId);
    this.backToToken(notice);
  }

  backToToken(notice: string): void {
    this.form = null;
    this.notice = notice;
    this.step = 'token';
  }

  /**
   * The first start failed and setup mode is back, with a new process and
   * token. `reason` is health's fixed summary, shown as it is (#348).
   */
  setupAgain(reason: string): void {
    this.api.clearSession();
    this.finish = null;
    this.backToToken(reason);
  }

  reload(): void {
    this.document.location.reload();
  }

  private started(health: SetupHealth): void {
    this.bootId = health.boot_id;
    if (health.mode === 'normal') {
      this.step = 'normal';
      return;
    }
    // Health's last_failure is a fixed summary that already says what failed (#348).
    this.backToToken(health.last_failure ?? '');
  }

  /** The form as read, with the entries kept for this start of the setup program put back. */
  private show(form: SetupForm): void {
    this.confirm = { admin: '', worker: '', same: !form.worker.ui_password_set };
    this.proposed = { workerName: form.worker.name, dataPath: form.data_folder.path };
    const draft = this.kept?.bootId === this.bootId ? this.kept : readDraft(this.bootId);
    if (draft) this.note = draft.secrets ? '' : 'What you entered is still here. Only passwords and keys have to be entered again.';
    else this.note = this.kept ? 'Setup was started again in the meantime, so please enter everything once more.' : '';
    this.kept = null;
    this.more = draft?.values.more ?? false;
    if (draft) applyDraft(form, this.confirm, draft);
    else dropDraft();
    this.form = form;
    this.step = 'form';
    const named = this.route.snapshot.queryParamMap.get(STEP_PARAM);
    if (draft && isStep(named)) {
      this.place = named;
      return;
    }
    // An address this page does not know: the last step gives way to the first one that is not done.
    this.place = draft && named !== null ? 'check' : 'computer';
    this.go(this.place, named !== null);
  }

  private moved(named: string | null): void {
    if (isStep(named)) this.place = named;
    else if (this.step === 'form') this.leaving();
  }

  /** Back from the first step. */
  private leaving(): void {
    if (this.openedAlone()) {
      this.location.forward();
      return;
    }
    const data: ConfirmDialogData = {
      title: 'Leave the setup?', confirmText: 'Leave',
      message: 'Sethlans is not set up yet. What you entered stays in this tab, without passwords and keys.',
    };
    this.dialog.open<ConfirmDialogComponent, ConfirmDialogData, boolean>(ConfirmDialogComponent, { data })
      .afterClosed().subscribe(leave => leave ? this.location.back() : this.location.forward());
  }

  private noteHistory(): void {
    try {
      if (sessionStorage.getItem(ALONE_KEY) === null) sessionStorage.setItem(ALONE_KEY, String(history.length <= 1));
    } catch { /* no storage: the question is asked */ }
  }

  private openedAlone(): boolean {
    try {
      return sessionStorage.getItem(ALONE_KEY) === 'true';
    } catch {
      return false;
    }
  }
}
