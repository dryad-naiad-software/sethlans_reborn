// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, EventEmitter, Input, Output, computed, inject } from '@angular/core';
import { HttpErrorResponse } from '@angular/common/http';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Observable, filter, switchMap } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { Worker, WorkerService } from '../../core/services/worker.service';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { actionErrorText } from './worker-cards.util';
import { RenameWorkerDialogComponent } from './rename-worker-dialog.component';

/** The confirm text of Remove (WM-ADM-2): the jobs go back to the queue. */
export function removeMessage(w: Worker): string {
  const base = `Remove ${w.name}? Its jobs go back to the queue.`;
  return w.set_up_with_manager ? `${base} The local worker comes back at the next manager start.` : base;
}

/** The confirm text of Revoke token (WM-ID-3): the worker is pending again after it enrolls. */
export function revokeMessage(w: Worker): string {
  return `Revoke the token of ${w.name}? The worker stops working at once. When it enrolls again it waits `
    + 'for your approval.';
}

/** The confirm text of Force re-enroll (WM-ID-3). */
export function reenrollMessage(w: Worker): string {
  return `Force ${w.name} to enroll again? Its token is deleted, so it stops working at once. `
    + 'It enrolls again with its machine id and waits for your approval before it takes jobs.';
}

/** Admin buttons of one worker row: Accept (pending), Rename, Disable / Enable, token actions, Remove (WM-ADM-1). */
@Component({
  selector: 'app-worker-actions',
  standalone: true,
  imports: [MatButtonModule],
  template: `
    @if (isAdmin()) {
      @if (worker.approval === 'pending') {
        <button mat-stroked-button type="button" class="accept-btn" [disabled]="busy" [attr.aria-label]="'Accept ' + worker.name" (click)="accept()">Accept</button>
      }
      @if (worker.disabled) {
        <button mat-stroked-button type="button" class="enable-btn" [disabled]="busy" [attr.aria-label]="'Enable ' + worker.name" (click)="enable()">Enable</button>
      } @else {
        <button mat-stroked-button type="button" class="disable-btn" [disabled]="busy" [attr.aria-label]="'Disable ' + worker.name" (click)="disable()">Disable</button>
      }
      <button mat-stroked-button type="button" class="rename-btn" [disabled]="busy" [attr.aria-label]="'Rename ' + worker.name" (click)="rename()">Rename</button>
      @if (worker.has_token) {
        <button mat-stroked-button type="button" class="revoke-btn" [disabled]="busy" [attr.aria-label]="'Revoke the token of ' + worker.name" (click)="revoke()">Revoke token</button>
        <button mat-stroked-button type="button" class="reenroll-btn" [disabled]="busy" [attr.aria-label]="'Force ' + worker.name + ' to re-enroll'" (click)="reenroll()">Force re-enroll</button>
      }
      <button mat-stroked-button type="button" class="remove-btn" [disabled]="busy" [attr.aria-label]="'Remove ' + worker.name" (click)="remove()">Remove</button>
    }
  `,
  styles: [`:host { display: inline-flex; gap: 4px; flex-wrap: wrap; }`],
})
export class WorkerActionsComponent {
  private readonly service = inject(WorkerService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);
  private readonly auth = inject(AuthService);
  readonly isAdmin = computed(() => this.auth.user?.is_admin ?? false);

  @Input({ required: true }) worker!: Worker;
  /** The action's answer: the worker row to show. */
  @Output() changed = new EventEmitter<Worker>();
  /** The list must load again (a token action, or a changed verify code). */
  @Output() reload = new EventEmitter<void>();
  /** The worker was removed; the row goes. */
  @Output() removed = new EventEmitter<string>();
  busy = false;

  /** Sends the verify code shown on the row, so a worker that enrolled again meanwhile is not accepted (WM-ID-5). */
  accept(): void {
    const code = this.worker.verify_code;
    if (!code) {
      this.snackBar.open('This worker has no verify code yet. Wait for its next enrollment.', 'Dismiss', { duration: 5000 });
      return;
    }
    this.confirm('Accept worker',
      `Verify code: ${code}. Accept the worker named "${this.worker.name}" only if this code matches the one shown on the worker. It will start taking jobs.`,
      'Accept', () => this.service.accept(this.worker.uuid, code));
  }

  rename(): void {
    this.dialog.open(RenameWorkerDialogComponent, { data: this.worker, width: '420px' }).afterClosed().pipe(
      filter((answer): answer is Worker => !!answer),
    ).subscribe(answer => this.changed.emit(answer));
  }

  revoke(): void {
    this.confirm('Revoke token', revokeMessage(this.worker), 'Revoke token',
      () => this.service.revokeToken(this.worker.uuid), () => this.reload.emit());
  }

  reenroll(): void {
    this.confirm('Force re-enroll', reenrollMessage(this.worker), 'Force re-enroll',
      () => this.service.forceReenroll(this.worker.uuid), () => this.reload.emit());
  }

  disable(): void {
    this.confirm('Disable worker', `Disable ${this.worker.name}? It takes no new jobs until you enable it. Its running jobs go back to the queue.`,
      'Disable', () => this.service.disable(this.worker.uuid));
  }

  enable(): void {
    this.confirm('Enable worker', `Enable ${this.worker.name}?`, 'Enable',
      () => this.service.enable(this.worker.uuid));
  }

  remove(): void {
    const uuid = this.worker.uuid;
    this.confirm('Remove worker', removeMessage(this.worker), 'Remove', () => this.service.remove(uuid), () =>
      this.removed.emit(uuid));
  }

  private confirm(
    title: string, message: string, confirmText: string,
    call: () => Observable<Worker | void | { detail: string }>, done?: () => void,
  ): void {
    const data: ConfirmDialogData = { title, message, confirmText };
    this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(
      filter(Boolean),
      switchMap(() => {
        this.busy = true;
        return call();
      }),
    ).subscribe({
      next: (answer) => {
        this.busy = false;
        if (done) done(); else this.changed.emit(answer as Worker);
      },
      error: (err: HttpErrorResponse) => {
        this.busy = false;
        if (err.status === 404 && done) { done(); return; }
        // The code changed (409) or was refused (400): load the row again so the new code shows.
        if (err.status === 409 || err.status === 400) this.reload.emit();
        this.snackBar.open(actionErrorText(err.status, err.error), 'Dismiss', { duration: 5000 });
      },
    });
  }
}
