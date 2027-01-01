// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, DestroyRef, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatDialog } from '@angular/material/dialog';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { of, switchMap, tap } from 'rxjs';
import { AccountSettings, UserAdminService } from '../../core/services/user-admin.service';
import { asked } from '../../shared/ask.util';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { SaveState } from './save-state';
import { SettingFieldComponent } from './setting-field.component';
import { SettingRowComponent } from './setting-row.component';

/** Shown while anyone can sign up without an admin (UR-WEB-5), and before it is turned that way. */
export const NO_APPROVAL_WARNING = 'With approval off, anyone who signs up can send scenes. Scenes from people you do not know'
  + " are checked, not sandboxed, and run as the render machines' own account.";

const QUESTION: ConfirmDialogData = {
  title: 'Let people in without an admin?', message: NO_APPROVAL_WARNING, confirmText: 'Let them in',
};

const MAX_LIMIT = 1_000_000;

/** Anybody can make an account and is in at once. */
function open(settings: AccountSettings): boolean {
  return settings.signup_enabled && !settings.signup_needs_approval;
}

/** Sign-up on or off, whether an admin accepts new accounts, and the scene space of each person (UR-WEB-5). */
@Component({
  selector: 'app-account-settings',
  standalone: true,
  imports: [MatSlideToggleModule, SettingFieldComponent, SettingRowComponent],
  template: `
    <div class="panel settings">
      <app-setting-row key="sign-up" title="People can sign up" text="Shows a sign-up link on the sign-in page."
                       [state]="signUp" [unread]="unread()" (again)="load()">
        @if (shown(); as now) {
          <mat-slide-toggle class="signup-toggle" hideIcon aria-labelledby="sign-up-title" aria-describedby="sign-up-text"
                            disabledInteractive [checked]="now.signup_enabled" [disabled]="busy()" (change)="turnSignUp($event.checked)" />
        }
      </app-setting-row>
      <app-setting-row key="approval" title="An admin accepts new accounts" text="Nobody gets in before you say yes."
                       [state]="approval" [unread]="unread()" (again)="load()">
        @if (saved()?.signup_needs_approval === false) { <p more class="approval-warning">{{ warning }}</p> }
        @if (shown(); as now) {
          <mat-slide-toggle class="approval-toggle" hideIcon aria-labelledby="approval-title" aria-describedby="approval-text"
                            disabledInteractive [checked]="now.signup_needs_approval" [disabled]="busy()" (change)="turnApproval($event.checked)" />
        }
      </app-setting-row>
      <app-setting-row key="scene-limit" title="Scene space for each person" [typed]="true" text="Leave it empty for no limit. Admins have no limit."
                       [state]="space" [unread]="unread()" (again)="load()">
        @if (saved(); as now) {
          <app-setting-field #field key="scene-limit" unit="GB" [busy]="busy()" [check]="checkLimit"
                             [value]="limitText(now)" (save)="saveLimit($event, field)" />
        }
      </app-setting-row>
    </div>
  `,
  styles: [`.approval-warning { margin: 4px 0 0; color: var(--bad); font-size: 13px; }`],
})
export class AccountSettingsComponent implements OnInit {
  private readonly service = inject(UserAdminService);
  private readonly dialog = inject(MatDialog);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly warning = NO_APPROVAL_WARNING;
  protected readonly signUp = new SaveState();
  protected readonly approval = new SaveState();
  protected readonly space = new SaveState();
  /** One at a time: each change is sent together with the other settings as they are then. */
  protected readonly busy = computed(() => this.signUp.saving() || this.approval.saving() || this.space.saving());

  /** As the server has them; null until they are known. */
  protected readonly saved = signal<AccountSettings | null>(null);
  /** The change somebody just made, until the server has answered. */
  private readonly wanted = signal<Partial<AccountSettings>>({});
  protected readonly shown = computed(() => {
    const saved = this.saved();
    return saved && { ...saved, ...this.wanted() };
  });
  protected readonly unread = signal(false);

  ngOnInit(): void { this.load(); }

  protected load(): void {
    this.service.settings().pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: settings => { this.unread.set(false); this.saved.set(settings); },
      error: () => this.unread.set(true),
    });
  }

  protected turnSignUp(on: boolean): void {
    // With approval off this lets everybody in, just as turning approval off does.
    this.turn({ signup_enabled: on }, this.signUp, on && !this.saved()!.signup_needs_approval);
  }

  protected turnApproval(on: boolean): void {
    this.turn({ signup_needs_approval: on }, this.approval, !on);
  }

  protected saveLimit(text: string, field: SettingFieldComponent): void {
    this.save({ user_scene_limit_gb: text ? Number(text) : null }, this.space, { done: () => field.done(text) });
  }

  protected limitText(settings: AccountSettings): string { return settings.user_scene_limit_gb?.toString() ?? ''; }

  protected readonly checkLimit = (text: string): string =>
    !text || (/^\d{1,7}$/.test(text) && Number(text) >= 1 && Number(text) <= MAX_LIMIT)
      ? '' : 'A whole number of GB from 1 to 1000000, or nothing.';

  private turn(change: Partial<AccountSettings>, state: SaveState, ask: boolean): void {
    this.wanted.set(change);
    if (!ask) return this.save(change, state);
    state.clear();
    this.dialog.open(ConfirmDialogComponent, { data: QUESTION }).afterClosed().subscribe((sure: unknown) => {
      if (sure === true) this.save(change, state, { sure: true });
      else this.wanted.set({});
    });
  }

  /**
   * Reads the settings first, so that only this change differs from what another admin may have set meanwhile.
   * When it opens the farm to everybody only because of that, it asks now, unless `sure`: the question was answered.
   */
  private save(change: Partial<AccountSettings>, state: SaveState, { sure = false, done = (): void => undefined } = {}): void {
    this.service.settings().pipe(
      tap(now => this.saved.set(now)),
      switchMap(now => {
        const next = { ...now, ...change };
        const agreed = sure || !open(next) || open(now) ? of(true) : asked(this.dialog, QUESTION);
        return agreed.pipe(switchMap(() => this.service.saveSettings(next)));
      }),
      state.follow(),
    ).subscribe({
      next: settings => { this.saved.set(settings); done(); },
      error: () => this.wanted.set({}),
      complete: () => this.wanted.set({}), // saved, or the question was answered with Cancel
    });
  }
}
