// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, ElementRef, EventEmitter, Injector, OnInit, Output, afterNextRender, inject } from '@angular/core';
import { ActivatedRoute } from '@angular/router';
import { Clipboard } from '@angular/cdk/clipboard';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { filter, switchMap } from 'rxjs';
import { ManagerSummary, ManagerSummaryService } from '../../core/services/manager-summary.service';
import { RegenerateKeyDialogComponent } from './regenerate-key-dialog.component';

/** "Add a machine" (WM-KEY-1): what to do on the new machine, the key with Copy and a new one, address, certificate. */
@Component({
  selector: 'app-enrollment-key-panel',
  standalone: true,
  imports: [MatButtonModule],
  template: `
    <section id="add-worker" class="box" aria-labelledby="add-title">
      <h2 id="add-title">Add a machine</h2>
      @if (summary) {
        <ol>
          <li>Install Sethlans on the new machine and open its setup page.</li>
          <li>Choose "Only render", pick this manager or type its address, and enter the enrollment key.</li>
          <li>The machine then appears on this page with a code. Accept it if that machine shows the same code.</li>
        </ol>
        <dl>
          <div><dt>Enrollment key</dt><dd><code class="key">{{ summary.enrollment_key }}</code></dd></div>
          <div><dt>Address of this manager</dt><dd class="manager-url">{{ summary.manager_url }}</dd></div>
          <div><dt>Certificate fingerprint</dt><dd class="fingerprint">{{ summary.cert_fingerprint }}</dd></div>
        </dl>
      } @else if (failed) {
        <p class="failed" role="alert">Could not load the enrollment key. Close this and open it again to try once more.</p>
      }
      <div class="buttons">
        @if (summary) {
          <button mat-stroked-button type="button" class="copy-btn" (click)="copy()">{{ copied ? 'Copied' : 'Copy the key' }}</button>
          <button mat-stroked-button type="button" class="regenerate-btn" disabledInteractive [disabled]="busy" (click)="regenerate()">Make a new key</button>
        }
        <button mat-button type="button" class="close-btn" (click)="closed.emit()">Close</button>
      </div>
    </section>
  `,
  styles: [`
    .box { margin-top: 16px; padding: 15px 20px; border: 1px solid var(--line); border-radius: 8px; background: var(--card); }
    h2 { margin: 0 0 8px; font-size: 16px; }
    ol { margin: 0 0 14px; padding-left: 20px; }
    li + li { margin-top: 4px; }
    dl { display: grid; gap: 10px; margin: 0 0 14px; }
    dt { color: var(--dim); font-size: 13px; }
    dd { margin: 0; overflow-wrap: anywhere; }
    .key { display: inline-block; padding: 6px 12px; border-radius: 6px; font: 600 18px/1.4 Consolas, 'Courier New', monospace; background: var(--track); user-select: all; }
    .failed { color: var(--bad); }
    .buttons { display: flex; flex-wrap: wrap; gap: 8px; }
  `],
})
export class EnrollmentKeyPanelComponent implements OnInit {
  private readonly service = inject(ManagerSummaryService);
  private readonly dialog = inject(MatDialog);
  private readonly clipboard = inject(Clipboard);
  private readonly snackBar = inject(MatSnackBar);
  private readonly route = inject(ActivatedRoute, { optional: true });
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  /** Pending workers were removed with the old key: the page loads its list again. */
  @Output() pendingRemoved = new EventEmitter<void>();
  /** The person is done with it. */
  @Output() closed = new EventEmitter<void>();
  summary: ManagerSummary | null = null;
  failed = false;
  copied = false;
  busy = false;

  ngOnInit(): void {
    this.service.get().subscribe({ next: s => { this.summary = s; this.scrollToPanel(); }, error: () => { this.failed = true; } });
  }

  /** The link on Home opens `/workers#add-worker` (WM-KEY-3): bring the panel into view once it is drawn. */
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
    if (this.busy) return;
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
        this.snackBar.open('Could not make a new key; try again.', 'Dismiss', { duration: 5000 });
      },
    });
  }
}
