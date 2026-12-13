// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, ElementRef, EventEmitter, Injector, OnInit, Output, afterNextRender, inject } from '@angular/core';
import { ActivatedRoute } from '@angular/router';
import { Clipboard } from '@angular/cdk/clipboard';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { filter, switchMap } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { ManagerSummary, ManagerSummaryService } from '../../core/services/manager-summary.service';
import { RegenerateKeyDialogComponent } from './regenerate-key-dialog.component';

/** The "Add a worker" panel of the Workers page (WM-KEY-1): key with Copy and Regenerate, address, certificate. */
@Component({
  selector: 'app-enrollment-key-panel',
  standalone: true,
  imports: [MatButtonModule, MatCardModule],
  template: `
    @if (summary) {
      <mat-card id="add-worker" class="panel">
        <mat-card-header><mat-card-title>Add a worker</mat-card-title></mat-card-header>
        <mat-card-content>
          <p>On the new machine, set up a worker and enter this manager's address and key.</p>
          <dl>
            <dt>Manager address</dt><dd class="manager-url">{{ summary.manager_url }}</dd>
            <dt>Enrollment key</dt><dd><code class="key">{{ summary.enrollment_key }}</code></dd>
            <dt>Certificate fingerprint</dt><dd class="fingerprint">{{ summary.cert_fingerprint }}</dd>
          </dl>
        </mat-card-content>
        <mat-card-actions>
          <button mat-button type="button" class="copy-btn" (click)="copy()">{{ copied ? 'Copied' : 'Copy' }}</button>
          <button mat-button type="button" class="regenerate-btn" [disabled]="busy" (click)="regenerate()">Regenerate</button>
        </mat-card-actions>
      </mat-card>
    }
  `,
  styles: [`
    .panel { margin-bottom: 16px; max-width: 700px; }
    dt { font-weight: 500; margin-top: 8px; }
    dd { margin: 0; word-break: break-all; }
    .key {
      display: block; padding: 8px; font-family: monospace; font-size: 18px;
      background: rgba(0, 0, 0, 0.05); user-select: all;
    }
  `],
})
export class EnrollmentKeyPanelComponent implements OnInit {
  private readonly auth = inject(AuthService);
  private readonly service = inject(ManagerSummaryService);
  private readonly dialog = inject(MatDialog);
  private readonly clipboard = inject(Clipboard);
  private readonly snackBar = inject(MatSnackBar);
  private readonly route = inject(ActivatedRoute, { optional: true });
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  /** Pending workers were removed with the old key: the page loads its list again. */
  @Output() pendingRemoved = new EventEmitter<void>();
  summary: ManagerSummary | null = null;
  copied = false;
  busy = false;

  ngOnInit(): void {
    if (!this.auth.user?.is_staff) return;
    // Optional panel: a failure leaves the page as it is.
    this.service.get().subscribe({ next: s => { this.summary = s; this.scrollToPanel(); }, error: () => { this.summary = null; } });
  }

  /** The dashboard link opens `/workers#add-worker` (WM-KEY-3): bring the panel into view once it is drawn. */
  private scrollToPanel(): void {
    if (this.route?.snapshot.fragment !== 'add-worker') return;
    afterNextRender(() => this.host.nativeElement.querySelector('#add-worker')?.scrollIntoView(), { injector: this.injector });
  }

  copy(): void {
    if (this.summary && this.clipboard.copy(this.summary.enrollment_key)) {
      this.copied = true;
    } else {
      this.snackBar.open('Could not copy; select the key and copy it by hand.', 'Dismiss', { duration: 5000 });
    }
  }

  regenerate(): void {
    this.dialog.open(RegenerateKeyDialogComponent).afterClosed().pipe(
      filter((choice): choice is { removePending: boolean } => !!choice),
      switchMap(choice => {
        this.busy = true;
        return this.service.regenerateKey(choice.removePending);
      }),
    ).subscribe({
      next: answer => {
        this.busy = false;
        this.copied = false;
        if (this.summary) this.summary = { ...this.summary, enrollment_key: answer.enrollment_key };
        if (answer.removed_pending > 0) this.pendingRemoved.emit();
      },
      error: () => {
        this.busy = false;
        this.snackBar.open('Could not regenerate the key; try again.', 'Dismiss', { duration: 5000 });
      },
    });
  }
}
