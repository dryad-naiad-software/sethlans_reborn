// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, EventEmitter, Input, Output, computed, inject } from '@angular/core';
import { HttpErrorResponse } from '@angular/common/http';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { filter } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { Worker, WorkerService } from '../../core/services/worker.service';
import { ConfirmDialogComponent, ConfirmDialogData } from '../../shared/confirm-dialog.component';
import { actionErrorText } from './worker-cards.util';
import { benchmarkLine } from './worker-benchmarks.util';

/** The benchmark lines of one worker row and the admin's "Run again" button (BM-15, BM-16). */
@Component({
  selector: 'app-worker-benchmarks',
  standalone: true,
  imports: [MatButtonModule],
  template: `
    @if (lines.length > 0) {
      <ul class="benchmark-lines">
        @for (line of lines; track $index) { <li>{{ line }}</li> }
      </ul>
      @if (isAdmin()) {
        <button mat-stroked-button type="button" class="rerun-btn" [disabled]="busy"
                [attr.aria-label]="'Run the benchmarks of ' + worker.name + ' again'"
                (click)="rerun()">Run again</button>
      }
    }
  `,
  styles: [`
    .benchmark-lines { margin: 4px 0; padding-left: 16px; font-size: 12px; color: var(--dim); }
  `],
})
export class WorkerBenchmarksComponent {
  private readonly service = inject(WorkerService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);
  private readonly auth = inject(AuthService);
  readonly isAdmin = computed(() => this.auth.user?.is_admin ?? false);

  @Input({ required: true }) worker!: Worker;
  /** The list must load again after Run again. */
  @Output() reload = new EventEmitter<void>();
  busy = false;

  get lines(): string[] {
    return (this.worker.benchmark_display ?? []).map(benchmarkLine);
  }

  rerun(): void {
    const data: ConfirmDialogData = {
      title: 'Run benchmarks again',
      message: `Run the benchmarks of ${this.worker.name} again? Its devices take no Blender job until the new runs pass.`,
      confirmText: 'Run again',
    };
    this.dialog.open(ConfirmDialogComponent, { data }).afterClosed().pipe(filter(Boolean))
      .subscribe(() => this.send());
  }

  private send(): void {
    this.busy = true;
    this.service.rerunBenchmarks(this.worker.uuid).subscribe({
      next: () => { this.busy = false; this.reload.emit(); },
      error: (err: HttpErrorResponse) => {
        this.busy = false;
        if (err.status === 404) this.reload.emit();
        this.snackBar.open(actionErrorText(err.status, err.error), 'Dismiss', { duration: 5000 });
      },
    });
  }
}
