// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, OnDestroy, OnInit, inject, signal } from '@angular/core';
import { Clipboard } from '@angular/cdk/clipboard';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { RouterLink } from '@angular/router';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Subscription } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { EnrollmentKeyNoticeService } from '../../core/services/enrollment-key-notice.service';

/**
 * The one-time enrollment key notice on Home (setup-rebuild
 * FR-WZ-9): shown to admins until one of them dismisses it. Non-admins
 * never ask (the endpoint is admin only), so they see nothing.
 */
@Component({
  selector: 'app-enrollment-key-notice',
  standalone: true,
  imports: [MatButtonModule, MatCardModule, RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (key(); as value) {
      <mat-card class="notice">
        <mat-card-header>
          <mat-card-title>Worker enrollment key</mat-card-title>
        </mat-card-header>
        <mat-card-content>
          <p>Other machines need this key to join this manager.
            Enter it in the setup there.</p>
          <code class="key">{{ value }}</code>
        </mat-card-content>
        <mat-card-actions>
          <button mat-button type="button" (click)="copy()">{{ copied() ? 'Copied' : 'Copy' }}</button>
          <a mat-button class="add-worker-link" routerLink="/workers" fragment="add-worker">Add a machine</a>
          <button mat-button type="button" (click)="dismiss()" [disabled]="dismissing()">Dismiss</button>
        </mat-card-actions>
      </mat-card>
    }
  `,
  styles: [`
    .notice { margin-bottom: 26px; max-width: 600px; }
    mat-card-title { font-size: 16px; line-height: 1.4; }
    p { margin: 4px 0 12px; color: var(--dim); }
    .key {
      display: block; padding: 8px 12px; border-radius: 6px; font-family: monospace; font-size: 16px;
      background: var(--track); word-break: break-all; user-select: all;
    }
  `],
})
export class EnrollmentKeyNoticeComponent implements OnInit, OnDestroy {
  private readonly auth = inject(AuthService);
  private readonly notices = inject(EnrollmentKeyNoticeService);
  private readonly clipboard = inject(Clipboard);
  private readonly snackBar = inject(MatSnackBar);
  private subscription?: Subscription;

  protected readonly key = signal<string | null>(null);
  protected readonly copied = signal(false);
  protected readonly dismissing = signal(false);

  ngOnInit(): void {
    if (!this.auth.user?.is_admin) {
      return;
    }
    this.subscription = this.notices.get().subscribe({
      next: notice => {
        this.key.set(notice.show ? notice.enrollment_key : null);
      },
      // The notice is optional: a failure leaves the dashboard as it is.
      error: () => {
        this.key.set(null);
      },
    });
  }

  ngOnDestroy(): void {
    this.subscription?.unsubscribe();
  }

  copy(): void {
    const key = this.key();
    if (key && this.clipboard.copy(key)) {
      this.copied.set(true);
    } else {
      this.snackBar.open('Could not copy; select the key and copy it by hand.', 'Dismiss', { duration: 5000 });
    }
  }

  dismiss(): void {
    this.dismissing.set(true);
    this.subscription?.unsubscribe();
    this.subscription = this.notices.dismiss().subscribe({
      next: () => {
        this.key.set(null);
        this.dismissing.set(false);
      },
      error: () => {
        this.dismissing.set(false);
        this.snackBar.open('Could not dismiss the notice; try again.', 'Dismiss', { duration: 5000 });
      },
    });
  }
}
