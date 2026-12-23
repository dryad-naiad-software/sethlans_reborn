// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, OnDestroy, computed, effect, inject } from '@angular/core';
import { DatePipe } from '@angular/common';
import { RouterLink } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatMenuModule } from '@angular/material/menu';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AuthService } from '../core/services/auth.service';
import { AdminNotification, NotificationService } from '../core/services/notification.service';

/** A server link is used only as an in-app path: one leading slash, never `//` or a scheme. */
export function safeLink(link: string): string {
  return /^\/(?!\/)/.test(link) ? link : '/workers';
}

/** The bell in the top bar (WM-AL-5): unread count, the latest alerts, Mark all read, Clear all. */
@Component({
  selector: 'app-notification-bell',
  standalone: true,
  imports: [DatePipe, RouterLink, MatButtonModule, MatIconModule, MatMenuModule],
  template: `
    @if (isAdmin()) {
      <button mat-icon-button type="button" class="bell-btn" [matMenuTriggerFor]="menu"
              (menuOpened)="load()" [attr.aria-label]="'Notifications, ' + notifications.unread() + ' unread'">
        <mat-icon>notifications</mat-icon>
        @if (notifications.unread() > 0) {
          <span class="unread-count">{{ notifications.unread() }}</span>
        }
      </button>
      <mat-menu #menu="matMenu" class="bell-menu">
        @for (n of items; track n.id) {
          <a mat-menu-item class="alert-item" [class.unread]="!n.acknowledged"
             [routerLink]="link(n)" (click)="read(n)">
            <span class="alert-line">
              @switch (n.kind) {
                @case ('worker_offline') { <strong class="alert-name">{{ n.worker_name }}</strong> went offline }
                @case ('worker_online') { <strong class="alert-name">{{ n.worker_name }}</strong> is back online }
                @case ('worker_pending') { <strong class="alert-name">{{ n.worker_name }}</strong> is waiting for approval }
                @case ('user_pending') { <strong class="alert-name">{{ n.user_name }}</strong> asks for an account }
                @case ('worker_renamed') {
                  @if (n.previous_name) { <strong class="alert-old-name">{{ n.previous_name }}</strong> is now }
                  <strong class="alert-name">{{ n.worker_name }}</strong>
                }
              }
              <small class="alert-time">{{ n.created_at | date:'short' }}</small>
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
    .bell-btn { position: relative; }
    .unread-count {
      position: absolute; top: 4px; right: 2px; min-width: 16px; padding: 0 4px; border-radius: 8px;
      background: #c62828; color: #fff; font-size: 11px; line-height: 16px;
    }
    .alert-line { display: block; }
    .alert-time { display: block; color: #666; }
    .unread .alert-line { font-weight: 500; }
    .no-alerts { display: block; padding: 8px 16px; }
  `],
})
export class NotificationBellComponent implements OnDestroy {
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
