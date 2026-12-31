// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, DestroyRef, ElementRef, OnInit, computed, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { RouterLink } from '@angular/router';
import { Subscription } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { isForbidden, refusalText } from '../../core/services/refusal-text.util';
import { AccountSettings, UserAdminService, UserRow } from '../../core/services/user-admin.service';
import { focusKeeper } from '../../shared/keep-focus.util';
import { SignUpBoxComponent } from './sign-up-box.component';
import { UserActionsService, UserChange } from './user-actions.service';
import { UserTableComponent } from './user-table.component';
import { peopleSentence, signUpText } from './user-text.util';

/** The Users page (UR-WEB-5): who waits for an account on top, then everybody who has one. */
@Component({
  selector: 'app-users-page',
  standalone: true,
  imports: [RouterLink, MatButtonModule, MatProgressSpinnerModule, SignUpBoxComponent, UserTableComponent],
  providers: [UserActionsService],
  template: `
    <div class="page-head">
      <div>
        <h1 #heading tabindex="-1">Users</h1>
        <p class="sentence">{{ sentence() }}</p>
      </div>
      <button mat-raised-button color="primary" type="button" class="add-person" (click)="actions.add()">Add a person</button>
    </div>
    @if (signUp(); as text) {
      <p class="sign-up">{{ text }} <a routerLink="/settings">Change it in Settings</a></p>
    }
    <p class="page-error" role="alert">
      @if (error()) {
        {{ error() }} <button mat-button type="button" class="again" (click)="load()">Try again</button>
      }
    </p>
    @if (loading()) {
      <mat-spinner diameter="40" />
    }
    <div class="people">
      @if (waiting().length) {
        <ul class="waiting" role="list">
          @for (user of waiting(); track user.id) {
            <li><app-sign-up-box [user]="user" /></li>
          }
        </ul>
      }
      @if (members().length) {
        <app-user-table [users]="members()" [me]="auth.user?.username" [limit]="settings()?.user_scene_limit_gb ?? null" />
      }
    </div>
  `,
  styles: [`
    .sign-up { margin: 6px 0 0; }
    .page-error { min-height: 20px; margin: 0; color: var(--bad); }
    .people { container: people / inline-size; }
    .waiting { display: grid; gap: 14px; margin: 0 0 20px; padding: 0; list-style: none; }
  `],
})
export class UsersPageComponent implements OnInit {
  protected readonly auth = inject(AuthService);
  protected readonly actions = inject(UserActionsService);
  private readonly service = inject(UserAdminService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  private readonly keepFocus = focusKeeper(this.heading);
  private reading?: Subscription;

  /** Null until the first answer. */
  private readonly users = signal<readonly UserRow[] | null>(null);
  protected readonly settings = signal<AccountSettings | null>(null);
  protected readonly loading = signal(true);
  protected readonly error = signal('');

  protected readonly sentence = computed(() => {
    const users = this.users();
    return users ? peopleSentence(users) : '';
  });
  protected readonly waiting = computed(() => (this.users() ?? []).filter(user => user.state === 'pending'));
  protected readonly members = computed(() => (this.users() ?? []).filter(user => user.state !== 'pending'));
  protected readonly signUp = computed(() => {
    const settings = this.settings();
    return settings && signUpText(settings);
  });

  constructor() {
    this.actions.changes.pipe(takeUntilDestroyed()).subscribe(change => this.apply(change));
    this.destroyRef.onDestroy(() => this.reading?.unsubscribe());
  }

  ngOnInit(): void {
    this.load();
    this.service.settings().pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: settings => this.settings.set(settings),
      error: () => undefined, // only a line and the limit beside the scenes are missing then
    });
  }

  protected load(): void {
    this.reading?.unsubscribe();
    this.reading = this.service.list().subscribe({
      next: users => {
        this.loading.set(false);
        this.error.set('');
        this.show(users);
      },
      error: err => {
        this.loading.set(false);
        // The interceptor already says what a 403 means.
        if (!isForbidden(err)) this.error.set(refusalText(err, 'The accounts could not be read.'));
      },
    });
  }

  private apply(change: UserChange): void {
    const users = this.users();
    // While the list is not there yet, or could not be read, one account would look like all of them.
    if ('reload' in change || !users) return this.load();
    // An answer that is still on its way may be older than this change.
    const readAgain = this.reading && !this.reading.closed;
    if ('gone' in change) this.show(users.filter(user => user.id !== change.gone));
    else if (users.some(user => user.id === change.row.id)) this.show(users.map(user => user.id === change.row.id ? change.row : user));
    else this.show([...users, change.row]);
    if (readAgain) this.load();
  }

  private show(users: readonly UserRow[]): void {
    this.keepFocus();
    this.users.set(users);
  }
}
