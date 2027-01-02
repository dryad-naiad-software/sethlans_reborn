// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, HostAttributeToken, OnDestroy, computed, effect, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { MatMenuModule } from '@angular/material/menu';
import { MatSnackBar } from '@angular/material/snack-bar';
import { safeLink } from '../core/services/alert-text.util';
import { AuthService } from '../core/services/auth.service';
import { dayAndTime } from '../shared/time-text.util';
import { AdminNotification, NotificationService } from '../core/services/notification.service';

/** The admins' alerts, an entry of the menu or, on a narrow window, of the top bar (WM-AL-5): unread count, the latest alerts, Mark all read, Clear all. */
@Component({
  selector: 'app-notification-bell',
  standalone: true,
  imports: [RouterLink, MatMenuModule],
  template: `
    @if (isAdmin()) {
      <button type="button" class="bell-btn" [matMenuTriggerFor]="menu"
              (menuOpened)="load()" [attr.aria-label]="'Alerts, ' + notifications.unread() + ' unread'">
        Alerts
        @if (notifications.unread() > 0) {
          <span class="unread-count">{{ notifications.unread() }}</span>
        }
      </button>
      <mat-menu #menu="matMenu" class="bell-menu" [xPosition]="side">
        @for (n of items; track n.id) {
          <a mat-menu-item class="alert-item" [class.unread]="!n.acknowledged"
             [routerLink]="link(n)" (click)="read(n)">
            <span class="alert-line">
              @switch (n.kind) {
                @case ('worker_offline') { <strong class="alert-name">{{ n.worker_name }}</strong> went offline }
                @case ('worker_online') { <strong class="alert-name">{{ n.worker_name }}</strong> is back online }
                @case ('worker_pending') { <strong class="alert-name">{{ n.worker_name }}</strong> is waiting for approval }
                @case ('user_pending') { <strong class="alert-name">{{ n.user_name }}</strong> asks for an account }
                @case ('sign_in_guessing') { <strong class="alert-name">{{ n.user_name }}</strong>: many wrong codes after the right password }
                @case ('disk_low') { {{ n.message }} }
                @case ('certificate_changed') { {{ n.message }} }
                @case ('worker_renamed') {
                  @if (n.previous_name) { <strong class="alert-old-name">{{ n.previous_name }}</strong> is now }
                  <strong class="alert-name">{{ n.worker_name }}</strong>
                }
              }
              <small class="alert-time">{{ time(n.created_at) }}</small>
            </span>
          </a>
        } @empty {
          <span class="no-alerts">No alerts.</span>
        }
        <button mat-menu-item type="button" class="mark-read-btn" [disabled]="!items.length" (click)="markAllRead()">Mark all read</button>
        <button mat-menu-item type="button" class="clear-btn" [disabled]="!items.length" (click)="clearAll()">Clear all</button>
      </mat-menu>
    }
  `,
  styles: [`
    .bell-btn {
      display: flex; align-items: center; gap: 6px; box-sizing: border-box; height: 44px; padding: 0 10px;
      border: 0; border-radius: 6px; background: none; color: var(--ink); font: inherit; cursor: pointer;
    }
    :host(.in-menu) .bell-btn { width: 100%; height: auto; padding: 9px 12px; }
    :host(.in-menu) .bell-btn:hover { background: color-mix(in srgb, var(--line) 50%, transparent); }
    .unread-count {
      min-width: 8px; padding: 0 6px; border-radius: 9px; text-align: center;
      background: var(--alert); color: var(--alert-ink); font-size: 12px; line-height: 18px;
    }
    /* As wide as Material lets a menu be. */
    .alert-item { min-width: min(280px, calc(100vw - 32px)); }
    .alert-line { display: block; white-space: normal; }
    .alert-time { display: block; color: var(--dim); }
    .unread .alert-line { font-weight: 600; }
    .no-alerts { display: block; padding: 8px 16px; }
  `],
})
export class NotificationBellComponent implements OnDestroy {
  /** In the bar of a phone the bell is at the right edge: there the list opens to the left, where it has room. */
  protected readonly side = inject(new HostAttributeToken('class'), { optional: true }) === 'in-menu' ? 'after' : 'before';
  readonly notifications = inject(NotificationService);
  private readonly auth = inject(AuthService);
  /** Follows the user live: a role change shows or hides the bell. */
  readonly isAdmin = computed(() => this.auth.user?.is_admin ?? false);
  private readonly snackBar = inject(MatSnackBar);
  items: AdminNotification[] = [];

  private fail(what: string): void {
    this.snackBar.open(`Could not ${what}; try again.`, 'Dismiss', { duration: 5000 });
  }

  constructor() {
    effect(() => {
      if (this.isAdmin()) this.notifications.start();
      else this.notifications.stop();
    });
  }

  ngOnDestroy(): void { this.notifications.stop(); }

  protected readonly time = dayAndTime;

  link(n: AdminNotification): string { return safeLink(n.link); }

  load(): void {
    this.notifications.latest().subscribe({ next: items => { this.items = items; }, error: () => this.fail('load the alerts') });
    this.notifications.refresh();
  }

  read(n: AdminNotification): void {
    if (n.acknowledged) return;
    this.notifications.acknowledge(n.id).subscribe({
      next: () => this.notifications.refresh(), error: () => this.fail('mark the alert read'),
    });
  }

  markAllRead(): void {
    this.notifications.acknowledgeAll().subscribe({
      next: () => { this.items = this.items.map(n => ({ ...n, acknowledged: true })); this.notifications.refresh(); },
      error: () => this.fail('mark the alerts read'),
    });
  }

  clearAll(): void {
    this.notifications.clearAll().subscribe({
      next: () => { this.items = []; this.notifications.refresh(); },
      error: () => this.fail('clear the alerts'),
    });
  }
}
